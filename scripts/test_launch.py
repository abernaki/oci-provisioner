import contextlib
import io
import json
import unittest

import launch

OCID = "ocid1.tenancy.oc1..secretpart"
FULL = (1, "", "ServiceError:\n" + json.dumps(
    {"status": 500, "code": "InternalError", "message": "Out of host capacity."}))
RUNNING = (0, json.dumps({"data": [{"lifecycle-state": "RUNNING"}]}), "")
OK = (0, json.dumps({"data": {"id": OCID}}), "")
NONE = (0, "", "")
UP = (0, json.dumps({"data": {"lifecycle-state": "RUNNING"}}), "")
GONE = (0, json.dumps({"data": {"lifecycle-state": "TERMINATED"}}), "")


def service_error(status, code, message):
    return "ServiceError:\n" + json.dumps({"status": status, "code": code, "message": message})


def fake(existing=(), launches=(), listing=None, state=UP):
    """existing: display names that already have an instance; launches: queued launch results."""
    calls, queue = [], list(launches)

    def oci(args):
        verb = args[args.index("instance") + 1]
        calls.append(verb)
        if verb == "list":
            if listing is not None:
                return listing
            return RUNNING if args[args.index("--display-name") + 1] in existing else NONE
        if verb == "get":
            return state
        return queue.pop(0)
    return oci, calls


def go(oci):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = launch.main(OCID, "key.pub", oci=oci, sleep=lambda s: None)
    return result, out.getvalue()


class LaunchTest(unittest.TestCase):
    def test_no_capacity_everywhere_is_not_a_failure(self):
        oci, calls = fake(launches=[FULL] * 6)
        self.assertEqual(go(oci)[0], "no-capacity")
        self.assertEqual(calls, ["list"] * 2 + ["launch"] * 6)

    def test_attempts_are_spaced_and_the_cli_does_not_retry(self):
        limited = (1, "", service_error(429, "TooManyRequests", "Too many requests"))
        sent, pauses = [], []

        def oci(args):
            sent.append(args)
            return NONE if "list" in args else limited
        with contextlib.redirect_stdout(io.StringIO()):
            launch.main(OCID, "key.pub", oci=oci, sleep=pauses.append)
        self.assertEqual(pauses, [30] * 6)
        self.assertTrue(all(a[0] == "--no-retry" for a in sent[2:]))

    def test_each_instance_stays_in_its_own_domain_and_alternates(self):
        launched = []

        def oci(args):
            if "list" in args:
                return NONE
            launched.append((args[args.index("--display-name") + 1],
                             args[args.index("--availability-domain") + 1]))
            return FULL
        go(oci)
        self.assertEqual(launched, launch.VMS * 3)
        self.assertEqual([ad for _, ad in launch.VMS],
                         ["dleJ:US-CHICAGO-1-AD-1", "dleJ:US-CHICAGO-1-AD-2"])

    def test_every_launch_asks_for_one_ocpu_and_six_gb(self):
        sent = []

        def oci(args):
            sent.append(args)
            return NONE if "list" in args else FULL
        with contextlib.redirect_stdout(io.StringIO()):
            launch.main(OCID, "key.pub", oci=oci, sleep=lambda s: None)
        for a in sent[2:]:
            self.assertEqual(json.loads(a[a.index("--shape-config") + 1]), {"ocpus": 1, "memoryInGBs": 6})

    def test_other_errors_fail_without_printing_ocids(self):
        bad = (1, "", service_error(404, "NotAuthorizedOrNotFound", f"no access to {OCID}"))
        oci, _ = fake(launches=[bad])
        with self.assertRaises(SystemExit) as e:
            go(oci)
        self.assertIn("NotAuthorizedOrNotFound", str(e.exception))
        self.assertNotIn("secretpart", str(e.exception))

    def test_quota_refusal_is_a_failure_not_a_retry(self):
        quota = (1, "", service_error(400, "QuotaExceeded", "quota exceeded"))
        oci, _ = fake(launches=[quota])
        with self.assertRaises(SystemExit):
            go(oci)

    def test_internal_error_that_is_not_capacity_fails(self):
        oci, _ = fake(launches=[(1, "", service_error(500, "InternalError", "boom"))])
        with self.assertRaises(SystemExit):
            go(oci)

    def test_both_launched_in_one_run(self):
        oci, calls = fake(launches=[OK, OK])
        result, out = go(oci)
        self.assertEqual(result, "launched")
        self.assertNotIn("secretpart", out)
        self.assertEqual(calls[:4], ["list", "list", "launch", "launch"])
        self.assertEqual(set(calls[4:]), {"get"})

    def test_instance_accepted_then_terminated_is_a_failure(self):
        oci, _ = fake(launches=[OK, OK], state=GONE)
        with self.assertRaises(SystemExit) as e:
            go(oci)
        self.assertIn("TERMINATED", str(e.exception))

    def test_launch_is_watched_for_two_minutes(self):
        pauses = []
        oci, _ = fake(launches=[OK, OK])
        with contextlib.redirect_stdout(io.StringIO()):
            launch.main(OCID, "key.pub", oci=oci, sleep=pauses.append)
        self.assertEqual(sum(pauses), 120)

    def test_the_image_is_ubuntu_2604_in_the_public_subnet(self):
        self.assertIn("aaaaaaaakdom2cqsv6psricdmv5pdaguihsdlzfmukuaue23t5tmqcqs2h7a", launch.IMAGE)
        self.assertIn("aaaaaaaam3sk3zkky3sgnuh6jrdpnnjfjkrrcqbpvmyiw7bqxwvrdcl63kxq", launch.SUBNET)

    def test_one_launched_and_the_other_still_missing_is_partial(self):
        oci, _ = fake(launches=[OK] + [FULL] * 5)
        self.assertEqual(go(oci)[0], "partial")

    def test_only_the_missing_instance_is_launched(self):
        launched = []

        def oci(args):
            if "list" in args:
                return RUNNING if args[args.index("--display-name") + 1] == "free-a1" else NONE
            if "get" in args:
                return UP
            launched.append(args[args.index("--display-name") + 1])
            return OK
        result, _ = go(oci)
        self.assertEqual(result, "launched")
        self.assertEqual(launched, ["free-a2"])

    def test_existing_instances_block_any_launch(self):
        oci, calls = fake(listing=RUNNING)
        self.assertEqual(go(oci)[0], "exists")
        self.assertEqual(calls, ["list", "list"])

    def test_failed_listing_fails_before_launching(self):
        oci, calls = fake(listing=(1, "", "ConfigFileNotFound: nope"))
        with self.assertRaises(SystemExit):
            go(oci)
        self.assertEqual(calls, ["list"])


if __name__ == "__main__":
    unittest.main()
