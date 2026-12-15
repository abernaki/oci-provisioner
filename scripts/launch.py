"""Try to launch the two free A1 instances, each in its own availability domain, up to 3 spaced attempts each.

Each instance is pinned to one domain: the tenancy's compute quota allows A1 only there.
Exit 0: launched, already exists, partly launched, or Oracle has no capacity / is rate limiting.
Exit 1: any other error. This repository is public: raw CLI output is never printed.
"""
import json
import os
import re
import subprocess
import sys
import time

VMS = [("free-a1", "dleJ:US-CHICAGO-1-AD-1"), ("free-a2", "dleJ:US-CHICAGO-1-AD-2")]
ADS = [ad for _, ad in VMS]
SHAPE_CONFIG = '{"ocpus":1,"memoryInGBs":6}'  # two of these are the Always Free 2 OCPU / 12 GB
ATTEMPTS = 3  # launch requests per instance
PAUSE = 30  # seconds after each refused request
IMAGE = "ocid1.image.oc1.us-chicago-1.aaaaaaaaqzxgc5f4hbxsoi4mhogsodroy5wgnvxcpuwpt77gt4wl3a3x6m2q"
# subnet-oci-public: a public subnet (internet gateway, no inbound rules). The old private subnet refuses public IPs,
# which made every launch fail at the VNIC step and the instance terminate about 50 seconds later.
SUBNET = "ocid1.subnet.oc1.us-chicago-1.aaaaaaaam3sk3zkky3sgnuh6jrdpnnjfjkrrcqbpvmyiw7bqxwvrdcl63kxq"


def run(args):
    p = subprocess.run(["oci", *args], capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def describe(stderr):
    """Return (retryable, safe one-line summary) for a failed CLI call."""
    start = stderr.find("{")
    if "ServiceError" in stderr and start >= 0:
        try:
            err, _ = json.JSONDecoder().raw_decode(stderr[start:])
        except ValueError:
            return False, "ServiceError with an unreadable body"
        status, code = err.get("status"), str(err.get("code"))
        message = re.sub(r"ocid1\.[\w.-]+", "<ocid>", str(err.get("message")))[:200]
        retryable = "out of host capacity" in message.lower() or status == 429
        return retryable, f"status={status} code={code} message={message}"
    kind = re.search(r"\b\w+(?:Error|Exception|NotFound)\b", stderr)
    return False, kind.group(0) if kind else "unrecognised CLI error"


def instance_exists(compartment, oci, name):
    code, out, err = oci(["compute", "instance", "list", "--compartment-id", compartment,
                          "--display-name", name, "--all"])
    if code != 0:
        raise SystemExit(f"Could not list instances: {describe(err)[1]}")
    # The CLI prints nothing at all for an empty list.
    data = json.loads(out)["data"] if out.strip() else []
    return any(i["lifecycle-state"] not in ("TERMINATING", "TERMINATED") for i in data)


def main(compartment, ssh_key_file, oci=run, sleep=time.sleep):
    """Return "exists" (both already there), "launched" (both there after this run), "partial" (this run
    launched one, the other is still missing) or "no-capacity"; exit non-zero on any other error."""
    missing = [(name, ad) for name, ad in VMS if not instance_exists(compartment, oci, name)]
    if not missing:
        print("Both instances already exist, nothing to do")
        return "exists"
    created = 0
    # rounds on the outside: a repeat request to the same domain 30 s later was answered 429
    for attempt in range(1, ATTEMPTS + 1):
        for name, ad in list(missing):
            print(f"Trying {name} in {ad} (attempt {attempt} of {ATTEMPTS})")
            code, _, err = oci([
                "--no-retry",
                "compute", "instance", "launch",
                "--availability-domain", ad,
                "--compartment-id", compartment,
                "--shape", "VM.Standard.A1.Flex",
                "--shape-config", SHAPE_CONFIG,
                "--image-id", IMAGE,
                "--subnet-id", SUBNET,
                "--ssh-authorized-keys-file", ssh_key_file,
                "--display-name", name,
                "--assign-public-ip", "true",
            ])
            if code == 0:
                print(f"Launched {name} in {ad}")
                missing.remove((name, ad))
                created += 1
                if not missing:
                    return "launched"
                continue
            retryable, summary = describe(err)
            if not retryable:
                raise SystemExit(f"Launch failed in {ad}: {summary}")
            print(f"Not launched: {summary}")
            sleep(PAUSE)
    return "partial" if created else "no-capacity"


if __name__ == "__main__":
    result = main(os.environ["OCI_COMPARTMENT"], os.path.expanduser("~/.ssh/id_rsa.pub"))
    with open(os.environ["GITHUB_OUTPUT"], "a") as f:
        f.write(f"result={result}\n")
    sys.exit(0)
