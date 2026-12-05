"""Try to launch the free A1 instance, up to 3 spaced attempts per availability domain.

Exit 0: launched, already exists, or Oracle has no capacity / is rate limiting.
Exit 1: any other error. This repository is public: raw CLI output is never printed.
"""
import json
import os
import re
import subprocess
import sys
import time

NAME = "free-a1"
ADS = ["dleJ:US-CHICAGO-1-AD-1", "dleJ:US-CHICAGO-1-AD-2", "dleJ:US-CHICAGO-1-AD-3"]
ATTEMPTS = 3  # launch requests per availability domain
PAUSE = 30  # seconds after each refused request
IMAGE = "ocid1.image.oc1.us-chicago-1.aaaaaaaaqzxgc5f4hbxsoi4mhogsodroy5wgnvxcpuwpt77gt4wl3a3x6m2q"
SUBNET = "ocid1.subnet.oc1.us-chicago-1.aaaaaaaa4a6iqjv6wdsspaud4nnck42vhlgl2gkpx773sihln3xsk4e3p7ia"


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


def instance_exists(compartment, oci):
    code, out, err = oci(["compute", "instance", "list", "--compartment-id", compartment,
                          "--display-name", NAME, "--all"])
    if code != 0:
        raise SystemExit(f"Could not list instances: {describe(err)[1]}")
    # The CLI prints nothing at all for an empty list.
    data = json.loads(out)["data"] if out.strip() else []
    return any(i["lifecycle-state"] not in ("TERMINATING", "TERMINATED") for i in data)


def main(compartment, ssh_key_file, oci=run, sleep=time.sleep):
    """Return "exists", "launched" or "no-capacity"; exit non-zero on any other error."""
    if instance_exists(compartment, oci):
        print(f"{NAME} already exists, nothing to do")
        return "exists"
    # rounds on the outside: a repeat request to the same domain 30 s later was answered 429
    for attempt in range(1, ATTEMPTS + 1):
        for ad in ADS:
            print(f"Trying {ad} (attempt {attempt} of {ATTEMPTS})")
            code, _, err = oci([
                "--no-retry",
                "compute", "instance", "launch",
                "--availability-domain", ad,
                "--compartment-id", compartment,
                "--shape", "VM.Standard.A1.Flex",
                "--shape-config", '{"ocpus":1,"memoryInGBs":4}',
                "--image-id", IMAGE,
                "--subnet-id", SUBNET,
                "--ssh-authorized-keys-file", ssh_key_file,
                "--display-name", NAME,
                "--assign-public-ip", "true",
            ])
            if code == 0:
                print(f"Launched in {ad}")
                return "launched"
            retryable, summary = describe(err)
            if not retryable:
                raise SystemExit(f"Launch failed in {ad}: {summary}")
            print(f"Not launched: {summary}")
            sleep(PAUSE)
    return "no-capacity"


if __name__ == "__main__":
    result = main(os.environ["OCI_COMPARTMENT"], os.path.expanduser("~/.ssh/id_rsa.pub"))
    with open(os.environ["GITHUB_OUTPUT"], "a") as f:
        f.write(f"result={result}\n")
    sys.exit(0)
