"""One conservative attempt. GitHub handles scheduling and notifications."""
import hashlib
import json
import os
import re
import sys
import time

REGION = "sa-saopaulo-1"
ARM, AMD = "VM.Standard.A1.Flex", "VM.Standard.E2.1.Micro"
SHAPES = (ARM, AMD)
TERMINAL = {"TERMINATED", "TERMINATING"}

def single_match(instances, name):
    matches = [i for i in instances if i.display_name == name and i.lifecycle_state not in TERMINAL]
    if len(matches) > 1:
        raise RuntimeError("Multiple instances already exist; no changes made.")
    return next(iter(matches), None)

def token_for(settings, shape):
    value = "\0".join(str(settings[k]) for k in
                      ("compartment", "subnet", "ad", "attempt_id", "arm_image", "amd_image", "ssh_public_key"))
    return hashlib.sha256((REGION + "\0" + settings["instance_name"] + "\0" + shape + "\0" + value).encode()).hexdigest()

def provider_error(error):
    if error.status == 429:
        return "rate_limited"
    if error.status == 500 and re.search(r"out of (?:host )?capacity", error.message or "", re.I):
        return "capacity"
    return "uncertain"

def run(api, settings, dry=False, sleep=time.sleep):
    for shape in SHAPES:
        instance = single_match(api.instances(), settings["instance_name"])
        if dry:
            return "read_check_ok"
        if instance:
            if instance.lifecycle_state != "RUNNING":
                return "exists_not_running"
            api.notify(instance)
            return "ready"
        try:
            api.launch(shape, token_for(settings, shape))
        except api.service_error as error:
            result = provider_error(error)
            if result == "capacity":
                if shape == ARM:
                    sleep(20)
                    continue
                return "no_capacity"
            if result == "rate_limited":
                return "rate_limited"
            # Disarm on ambiguous POST: another shape could create a duplicate.
            if error.status >= 500 or error.status <= 0:
                return "ambiguous_launch"
            raise
        except (TimeoutError, ConnectionError, api.transport_error):
            return "ambiguous_launch"
        return "launch_accepted"
    raise AssertionError("unreachable")

def validate(s):
    keys = ("user", "tenancy", "fingerprint", "compartment", "subnet", "ad",
            "attempt_id", "instance_name", "arm_image", "amd_image", "ssh_public_key", "notify_topic")
    if not isinstance(s, dict) or any(not isinstance(s.get(k), str) or not s[k].strip() for k in keys):
        raise ValueError("Missing configuration field.")
    for k, prefix in {"user":"user","tenancy":"tenancy","compartment":("compartment","tenancy"),
                      "subnet":"subnet","arm_image":"image","amd_image":"image","notify_topic":"onstopic"}.items():
        parts = s[k].split(".")
        allowed = (prefix,) if isinstance(prefix, str) else prefix
        if len(parts) < 5 or parts[0] != "ocid1" or parts[1] not in allowed:
            raise ValueError("Invalid identifier type.")
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+(?: [^\r\n]+)?", s["ssh_public_key"]):
        raise ValueError("Expected only the public SSH key.")
    if s["arm_image"] == s["amd_image"]:
        raise ValueError("ARM and AMD require separate images.")
    if not s["ad"].endswith("-AD-1") or "SA-SAOPAULO-1" not in s["ad"].upper():
        raise ValueError("Expected São Paulo AD-1.")

class Oracle:
    def __init__(self, oci, s, pem):
        self.service_error = oci.exceptions.ServiceError
        self.transport_error = oci.exceptions.RequestException
        self.oci = oci
        self.s = s
        config = {k: s[k] for k in ("user", "tenancy", "fingerprint")}
        config.update(region=REGION, key_content=pem)
        self.no_retry = oci.retry.NoneRetryStrategy()
        self.compute = oci.core.ComputeClient(config, timeout=(5, 15), retry_strategy=self.no_retry)
        self.ons = oci.ons.NotificationDataPlaneClient(config, timeout=(5, 15), retry_strategy=self.no_retry)

    def instances(self):
        return self.oci.pagination.list_call_get_all_results(
            self.compute.list_instances, self.s["compartment"], display_name=self.s["instance_name"],
            retry_strategy=self.no_retry).data

    def launch(self, shape, token):
        if shape not in SHAPES:
            raise ValueError("Shape outside allowlist.")
        core = self.oci.core.models
        arm = shape == ARM
        values = dict(
            compartment_id=self.s["compartment"], availability_domain=self.s["ad"],
            display_name=self.s["instance_name"], shape=shape,
            source_details=core.InstanceSourceViaImageDetails(
                image_id=self.s["arm_image" if arm else "amd_image"], source_type="image",
                boot_volume_size_in_gbs=50),
            create_vnic_details=core.CreateVnicDetails(subnet_id=self.s["subnet"], assign_public_ip=True),
            metadata={"ssh_authorized_keys": self.s["ssh_public_key"]},
        )
        if arm:
            values["shape_config"] = core.LaunchInstanceShapeConfigDetails(ocpus=1, memory_in_gbs=6)
        self.compute.launch_instance(core.LaunchInstanceDetails(**values),
                                     opc_retry_token=token, retry_strategy=self.no_retry)

    def notify(self, instance):
        detail = self.oci.ons.models.MessageDetails(
            title="VM lista en Oracle",
            body=f"La instancia {self.s['instance_name']} está RUNNING. Revisá su IP en la consola de Oracle.")
        self.ons.publish_message(self.s["notify_topic"], detail, retry_strategy=self.no_retry)

def main():
    import oci
    try:
        s = json.loads(os.environ["OCI_SETTINGS"])
        # Mask each single-line value separately; never log provider exceptions.
        for val in s.values():
            if isinstance(val, str) and val and not re.search(r"[\r\n]", val):
                print("::add-mask::" + val.replace("%", "%25"))
        validate(s)
        pem = os.environ["OCI_KEY_PEM"]
        result = run(Oracle(oci, s, pem), s, dry=os.environ["DRY_RUN"] == "true")
    except oci.exceptions.ServiceError as error:
        status = error.status if isinstance(error.status, int) else 0
        print(f"Oracle request did not complete as expected (HTTP {status}); no fallback attempted.", file=sys.stderr)
        return 1
    except Exception:
        print("Configuration, connection or instance-state check failed; details suppressed.", file=sys.stderr)
        return 1
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"result={result}\n")
    print(result)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
