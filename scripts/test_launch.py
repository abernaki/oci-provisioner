import contextlib
import io
import json
import unittest

import launch

OCID = "ocid1.tenancy.oc1..secretpart"


def service_error(status, code, message):
    return "ServiceError:\n" + json.dumps({"status": status, "code": code, "message": message})


def fake(listing=(0, "", ""), launches=()):
    calls, queue = [], list(launches)

    def oci(args):
        verb = args[args.index("instance") + 1]
        calls.append(verb)
        return listing if verb == "list" else queue.pop(0)
    return oci, calls


def go(oci):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = launch.main(OCID, "key.pub", oci=oci, sleep=lambda s: None)
    return result, out.getvalue()


class LaunchTest(unittest.TestCase):
    def test_no_capacity_everywhere_is_not_a_failure(self):
        full = (1, "", service_error(500, "InternalError", "Out of host capacity."))
        oci, calls = fake(launches=[full] * 9)
        self.assertEqual(go(oci)[0], "no-capacity")
        self.assertEqual(calls, ["list"] + ["launch"] * 9)

    def test_attempts_are_spaced_and_the_cli_does_not_retry(self):
        limited = (1, "", service_error(429, "TooManyRequests", "Too many requests"))
        sent, pauses = [], []

        def oci(args):
            sent.append(args)
            return (0, "", "") if "list" in args else limited
        with contextlib.redirect_stdout(io.StringIO()):
            launch.main(OCID, "key.pub", oci=oci, sleep=pauses.append)
        self.assertEqual(pauses, [30] * 9)
        self.assertTrue(all(a[0] == "--no-retry" for a in sent[1:]))

    def test_domains_alternate(self):
        full = (1, "", service_error(500, "InternalError", "Out of host capacity."))
        tried = []

        def oci(args):
            if "list" in args:
                return (0, "", "")
            tried.append(args[args.index("--availability-domain") + 1])
            return full
        go(oci)
        self.assertEqual(tried, launch.ADS * 3)

    def test_other_errors_fail_without_printing_ocids(self):
        bad = (1, "", service_error(404, "NotAuthorizedOrNotFound", f"no access to {OCID}"))
        oci, _ = fake(launches=[bad])
        with self.assertRaises(SystemExit) as e:
            go(oci)
        self.assertIn("NotAuthorizedOrNotFound", str(e.exception))
        self.assertNotIn("secretpart", str(e.exception))

    def test_internal_error_that_is_not_capacity_fails(self):
        oci, _ = fake(launches=[(1, "", service_error(500, "InternalError", "boom"))])
        with self.assertRaises(SystemExit):
            go(oci)

    def test_success_does_not_print_cli_output(self):
        oci, _ = fake(launches=[(0, json.dumps({"data": {"id": OCID}}), "")])
        result, out = go(oci)
        self.assertEqual(result, "launched")
        self.assertNotIn("secretpart", out)

    def test_existing_instance_blocks_a_second_launch(self):
        listing = (0, json.dumps({"data": [{"lifecycle-state": "RUNNING"}]}), "")
        oci, calls = fake(listing=listing)
        self.assertEqual(go(oci)[0], "exists")
        self.assertEqual(calls, ["list"])

    def test_failed_listing_fails_before_launching(self):
        oci, calls = fake(listing=(1, "", "ConfigFileNotFound: nope"))
        with self.assertRaises(SystemExit):
            go(oci)
        self.assertEqual(calls, ["list"])


if __name__ == "__main__":
    unittest.main()
