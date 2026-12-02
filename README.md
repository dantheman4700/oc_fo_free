# Oracle Free Tier Retry Launcher

A Python script that keeps retrying the launch of an Oracle Cloud Always Free ARM instance until Oracle has capacity.

## What it does and why

Oracle often has no free ARM capacity when you try to create an instance, and the API answers "Out of host capacity." This script sends the launch request again on a timer, tries each availability domain in turn, and stops once an instance is created or your instance limit is reached. It is a Python rewrite of the launch logic in [hitrov/oci-arm-host-capacity](https://github.com/hitrov/oci-arm-host-capacity), which is MIT licensed.

## Features

- Reads all settings from environment variables, or from a `.env` file through python-dotenv.
- Counts the instances in your compartment and stops without launching when `OCI_MAX_INSTANCES` is reached.
- Tries each availability domain in turn. Uses `OCI_AVAILABILITY_DOMAINS` if you set it, otherwise lists the domains of the tenancy.
- Treats the capacity and service-limit messages in `RETRYABLE_ERRORS`, and HTTP 429, as retryable. Any other service error stops the run.
- `--once` (the default) runs one attempt. `--loop` keeps retrying, with `--interval` seconds between attempts (default 60).
- Prints a status line for each attempt, as JSON.

## Hardware

None. The script runs on any computer with Python and network access to Oracle Cloud. You need an Oracle Cloud account with Always Free access.

## How it works

- `load_config()` reads the environment, loads `.env` if present, and checks the required keys. A missing key stops the run with exit code 1.
- `try_launch()` counts the existing instances in the compartment. If the count is at `OCI_MAX_INSTANCES`, it exits with code 0 and does not launch.
- For each availability domain, it builds the launch details and calls `launch_instance` through the `oci` SDK. On success it prints the instance ID and exits with code 0.
- A retryable error moves on to the next domain. If every domain fails that way, the attempt is retryable and exits with code 2. In `--loop` mode the script sleeps for `--interval` seconds and tries again. Other service errors are fatal and exit with code 1.

## Setup

Use Python 3 with `venv`. Run these from the repo folder.

Windows (Command Prompt):

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Linux or macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Open `.env` and replace each placeholder with your own values. `.env` is in `.gitignore`. Do not commit it.

Run one attempt:

```bash
python -m src.retry_free_instance --once
```

Retry until an instance is created, with 120 seconds between attempts:

```bash
python -m src.retry_free_instance --loop --interval 120
```

Exit codes:

- `0`: an instance was created, or the instance limit was reached.
- `1`: a configuration error, or a fatal OCI error.
- `2`: every availability domain returned a retryable error. Only seen with `--once`. `--loop` retries instead.

To run it on a schedule, run `--once` from cron or Windows Task Scheduler. Keep the schedule within the rules in [Responsible use](#responsible-use).

## Configuration

All settings are environment variables. The template is `.env.example`, which holds placeholders only.

Required:

- `OCI_TENANCY_OCID`, `OCI_USER_OCID`, `OCI_FINGERPRINT`, `OCI_REGION`: API signing details for your user.
- `OCI_PRIVATE_KEY_PATH` or `OCI_PRIVATE_KEY_CONTENT`: one of the two is required. The content form takes the PEM text, or the base64 of it.
- `OCI_COMPARTMENT_OCID`, `OCI_SUBNET_OCID`, `OCI_IMAGE_OCID`: where the instance is created.
- `OCI_SHAPE`, `OCI_OCPUS`, `OCI_MEMORY_GB`: the instance shape. The example uses `VM.Standard.A1.Flex` with 4 OCPUs and 24 GB. The script does not check these values against the Always Free limits.
- `OCI_MAX_INSTANCES`: the number of instances at which the script stops.
- `OCI_INSTANCE_NAME_PREFIX`: the display name prefix.

Optional:

- `OCI_PRIVATE_KEY_PASSPHRASE`: passphrase for the private key.
- `OCI_NETWORK_SECURITY_GROUP_IDS`: comma-separated list of network security group OCIDs.
- `OCI_AVAILABILITY_DOMAINS`: comma-separated list of domain names. If empty, the script lists the domains of the tenancy.
- `OCI_VNIC_ASSIGN_PUBLIC_IP`: `true` or `false`. Default `true`.
- `OCI_FAULT_DOMAIN`, `OCI_PRIVATE_IP`: placement and address for the VNIC.
- `OCI_SSH_PUBLIC_KEY`: the public key to put on the instance.
- `OCI_USER_DATA_FILE`: path to a cloud-init file.
- `OCI_BOOT_VOLUME_SIZE_GB`: boot volume size in GB.

## Status and known limitations

- The retryable error list is fixed in `src/retry_free_instance.py`. A new OCI message is treated as fatal until it is added to that list.
- The instance count is per compartment.
- The script creates instances only. It does not stop, delete or check them after the launch.
- TODO(owner): state the Python version and the OS this was last run on, and whether it has created an instance.

## Responsible use

- Follow Oracle's terms of service and the Always Free limits for your account. Do not use this to create more resources than your account allows.
- Keep the retry interval sensible. The default is 60 seconds and the examples use 120. A tight loop sends many requests to Oracle's API for no benefit.
- Run one copy of the script at a time, and stop it once the instance exists. `OCI_MAX_INSTANCES` stops it on its own after the limit is reached.

## Credits

- Based on [hitrov/oci-arm-host-capacity](https://github.com/hitrov/oci-arm-host-capacity), MIT License, Copyright (c) 2021 Alexander Hitrov. This project is a derivative and keeps the MIT license.
- Uses the [OCI Python SDK](https://github.com/oracle/oci-python-sdk) and [python-dotenv](https://github.com/theskumar/python-dotenv).

## License

MIT. See [LICENSE](LICENSE). The file is the upstream MIT text, Copyright (c) 2021 Alexander Hitrov.

<!-- TODO(owner): add photo/screenshot/GIF -->
