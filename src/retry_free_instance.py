import argparse
import base64
import binascii
import json
import os
import sys
import time
from dataclasses import dataclass
from typing import Iterable, List, Optional

import oci
from dotenv import load_dotenv


RETRYABLE_ERRORS = {
    "Out of host capacity.",
    "The following service limits were exceeded: standard-a1-memory-count, standard-a1-core-count.",
    "The following service limits were exceeded: standard-a1-core-count.",
    "The following service limits were exceeded: standard-a1-memory-count.",
}


@dataclass
class LaunchConfig:
    tenancy_ocid: str
    user_ocid: str
    region: str
    fingerprint: str
    private_key_path: Optional[str]
    private_key_content: Optional[str]
    private_key_passphrase: Optional[str]
    compartment_ocid: str
    subnet_ocid: str
    shape: str
    image_ocid: str
    ocpus: int
    memory_gb: int
    max_instances: int
    instance_name_prefix: str
    assign_public_ip: bool
    network_security_group_ids: List[str]
    fault_domain: Optional[str]
    private_ip: Optional[str]
    ssh_public_key: Optional[str]
    user_data_file: Optional[str]
    availability_domains: List[str]
    boot_volume_size_gb: Optional[int]


class RetryableError(Exception):
    pass


class ConfigError(Exception):
    pass


def parse_bool(value: str) -> bool:
    return value.lower() in {"1", "true", "yes", "on"}


def load_config() -> LaunchConfig:
    load_dotenv()

    def require(key: str) -> str:
        value = os.getenv(key)
        if not value:
            raise ConfigError(f"Missing required environment variable: {key}")
        return value

    def optional_int(key: str) -> Optional[int]:
        value = os.getenv(key)
        return int(value) if value else None

    private_key_path = os.getenv("OCI_PRIVATE_KEY_PATH")
    private_key_content = os.getenv("OCI_PRIVATE_KEY_CONTENT")

    if not private_key_path and not private_key_content:
        raise ConfigError("Provide either OCI_PRIVATE_KEY_PATH or OCI_PRIVATE_KEY_CONTENT")

    network_security_groups = [
        item.strip()
        for item in os.getenv("OCI_NETWORK_SECURITY_GROUP_IDS", "").split(",")
        if item.strip()
    ]

    availability_domains = [
        item.strip()
        for item in os.getenv("OCI_AVAILABILITY_DOMAINS", "").split(",")
        if item.strip()
    ]

    return LaunchConfig(
        tenancy_ocid=require("OCI_TENANCY_OCID"),
        user_ocid=require("OCI_USER_OCID"),
        region=require("OCI_REGION"),
        fingerprint=require("OCI_FINGERPRINT"),
        private_key_path=private_key_path,
        private_key_content=private_key_content,
        private_key_passphrase=os.getenv("OCI_PRIVATE_KEY_PASSPHRASE"),
        compartment_ocid=require("OCI_COMPARTMENT_OCID"),
        subnet_ocid=require("OCI_SUBNET_OCID"),
        shape=require("OCI_SHAPE"),
        image_ocid=require("OCI_IMAGE_OCID"),
        ocpus=int(require("OCI_OCPUS")),
        memory_gb=int(require("OCI_MEMORY_GB")),
        max_instances=int(require("OCI_MAX_INSTANCES")),
        instance_name_prefix=require("OCI_INSTANCE_NAME_PREFIX"),
        assign_public_ip=parse_bool(os.getenv("OCI_VNIC_ASSIGN_PUBLIC_IP", "true")),
        network_security_group_ids=network_security_groups,
        fault_domain=os.getenv("OCI_FAULT_DOMAIN"),
        private_ip=os.getenv("OCI_PRIVATE_IP"),
        ssh_public_key=os.getenv("OCI_SSH_PUBLIC_KEY"),
        user_data_file=os.getenv("OCI_USER_DATA_FILE"),
        availability_domains=availability_domains,
        boot_volume_size_gb=optional_int("OCI_BOOT_VOLUME_SIZE_GB"),
    )


def build_signer(config: LaunchConfig) -> oci.signer.Signer:
    private_key_location: Optional[str] = None
    private_key_content: Optional[str] = None

    if config.private_key_content:
        raw_value = config.private_key_content.strip()
        if "-----BEGIN" in raw_value:
            private_key_content = raw_value.replace("\\n", "\n")
        else:
            try:
                private_key_content = base64.b64decode(raw_value).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError) as exc:
                raise ConfigError("OCI_PRIVATE_KEY_CONTENT must be a PEM string or base64-encoded value") from exc
    else:
        if not config.private_key_path:
            raise ConfigError("Provide OCI_PRIVATE_KEY_PATH or OCI_PRIVATE_KEY_CONTENT")
        private_key_location = config.private_key_path

    return oci.signer.Signer(
        tenancy=config.tenancy_ocid,
        user=config.user_ocid,
        fingerprint=config.fingerprint,
        private_key_file_location=private_key_location,
        pass_phrase=config.private_key_passphrase,
        private_key_content=private_key_content,
    )


def build_compute_client(config: LaunchConfig) -> oci.core.ComputeClient:
    signer = build_signer(config)
    client_config = {
        "region": config.region,
        "tenancy": config.tenancy_ocid,
        "user": config.user_ocid,
        "fingerprint": config.fingerprint,
    }
    if config.private_key_path:
        client_config["key_file"] = config.private_key_path
    elif config.private_key_content:
        client_config["key_content"] = config.private_key_content
    return oci.core.ComputeClient(client_config, signer=signer)


def build_identity_client(config: LaunchConfig) -> oci.identity.IdentityClient:
    signer = build_signer(config)
    client_config = {
        "region": config.region,
        "tenancy": config.tenancy_ocid,
        "user": config.user_ocid,
        "fingerprint": config.fingerprint,
    }
    if config.private_key_path:
        client_config["key_file"] = config.private_key_path
    elif config.private_key_content:
        client_config["key_content"] = config.private_key_content
    return oci.identity.IdentityClient(client_config, signer=signer)


def count_existing_instances(client: oci.core.ComputeClient, config: LaunchConfig) -> int:
    response = oci.pagination.list_call_get_all_results(
        client.list_instances,
        compartment_id=config.compartment_ocid,
    )

    relevant_states = {"PROVISIONING", "RUNNING", "STARTING", "STOPPING", "STOPPED", "TERMINATING"}

    total = 0
    for instance in response.data:
        name = instance.display_name or ""
        if not name.startswith(config.instance_name_prefix):
            continue
        if instance.shape != config.shape:
            continue
        if instance.lifecycle_state not in relevant_states:
            continue
        total += 1

    return total


def list_availability_domains(client: oci.identity.IdentityClient, config: LaunchConfig) -> Iterable[str]:
    if config.availability_domains:
        for ad in config.availability_domains:
            yield ad
        return

    response = client.list_availability_domains(config.tenancy_ocid)
    for ad in response.data:
        yield ad.name


def construct_launch_details(config: LaunchConfig, availability_domain: str) -> oci.core.models.LaunchInstanceDetails:
    create_vnic_details = oci.core.models.CreateVnicDetails(
        subnet_id=config.subnet_ocid,
        assign_public_ip=config.assign_public_ip,
        nsg_ids=config.network_security_group_ids or None,
        private_ip=config.private_ip,
    )

    source_details = oci.core.models.InstanceSourceViaImageDetails(
        image_id=config.image_ocid,
        boot_volume_size_in_gbs=config.boot_volume_size_gb,
    )

    launch_kwargs = {
        "availability_domain": availability_domain,
        "compartment_id": config.compartment_ocid,
        "display_name": f"{config.instance_name_prefix}-{int(time.time())}",
        "shape": config.shape,
        "create_vnic_details": create_vnic_details,
        "metadata": {},
        "shape_config": oci.core.models.LaunchInstanceShapeConfigDetails(
            ocpus=config.ocpus,
            memory_in_gbs=config.memory_gb,
        ),
        "source_details": source_details,
    }

    if config.fault_domain:
        launch_kwargs["fault_domain"] = config.fault_domain

    if config.ssh_public_key:
        launch_kwargs["metadata"]["ssh_authorized_keys"] = config.ssh_public_key

    if config.user_data_file:
        with open(config.user_data_file, "rb") as fh:
            encoded_user_data = base64.b64encode(fh.read()).decode("utf-8")
        launch_kwargs["metadata"]["user_data"] = encoded_user_data

    return oci.core.models.LaunchInstanceDetails(**launch_kwargs)


def try_launch(config: LaunchConfig) -> None:
    compute_client = build_compute_client(config)
    identity_client = build_identity_client(config)

    existing = count_existing_instances(compute_client, config)
    if existing >= config.max_instances:
        print(json.dumps({
            "status": "skipped",
            "reason": "max_instances_reached",
            "count": existing,
        }))
        sys.exit(0)

    for ad in list_availability_domains(identity_client, config):
        print(f"Attempting launch in {ad}...")
        details = construct_launch_details(config, ad)

        try:
            response = compute_client.launch_instance(details)
            instance = response.data
            print(json.dumps({
                "status": "success",
                "availability_domain": ad,
                "instance_id": instance.id,
                "display_name": instance.display_name,
            }))
            sys.exit(0)
        except oci.exceptions.ServiceError as exc:
            message = exc.message or exc.status
            print(json.dumps({
                "status": "error",
                "availability_domain": ad,
                "code": exc.code,
                "message": message,
            }))
            if message in RETRYABLE_ERRORS or exc.status == 429:
                continue
            raise

    raise RetryableError("All availability domains returned retryable errors")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Retry Oracle Free Tier instance creation")
    parser.add_argument("--loop", action="store_true", help="Keep retrying until success")
    parser.add_argument("--interval", type=int, default=60, help="Seconds to sleep between retries when looping")
    parser.add_argument("--once", action="store_true", help="Attempt only once and exit")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> None:
    args = parse_args(argv)

    if args.loop and args.once:
        print("Use either --loop or --once, not both", file=sys.stderr)
        sys.exit(1)

    if not args.loop:
        args.once = True

    while True:
        try:
            config = load_config()
            try_launch(config)
        except ConfigError as exc:
            print(json.dumps({"status": "config_error", "message": str(exc)}))
            sys.exit(1)
        except RetryableError as exc:
            print(json.dumps({"status": "retry", "message": str(exc)}))
            exit_code = 2
        except oci.exceptions.ServiceError as exc:
            print(json.dumps({
                "status": "fatal_error",
                "code": exc.code,
                "message": exc.message,
            }))
            sys.exit(1)
        else:
            exit_code = 0

        if args.once or exit_code == 0:
            sys.exit(exit_code)

        print(f"Sleeping for {args.interval} seconds before retry...")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()

