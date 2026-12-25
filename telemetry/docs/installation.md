# Installation Guide

This guide covers different methods for installing the Windy Weather Telemetry System.

## Quick Install

The easiest way to install is using the provided script:

```bash
# Navigate to the project directory
cd windy/telemetry

# Run the installer (user mode, all components)
bash install.sh
```

Run it as the user the service should run as, not as root. It sets up the Python environment, creates `.env` with a random API key, then installs and starts the service. It also turns on lingering for your user (`loginctl enable-linger`), so that the service starts at boot and keeps running after you log out. If a step fails, the script stops and exits with an error.

The service runs from the folder the project is in. If you move the project or update it, run the script again. If `git pull` refuses to update because of local changes to `install.sh` (an earlier version of this guide used `chmod +x`), run `git checkout install.sh` first.

Only one install collects at a time: if you switch between these options, the script turns off the services from the earlier install that would do the same work. `--collector` and `--api` can be used together.

The install script supports several options:

```bash
# Install as a system service (asks for sudo, still runs as your user)
bash install.sh --system

# Install only the collector component
bash install.sh --collector

# Install only the API component
bash install.sh --api

# Install system-wide, collector only
bash install.sh --system --collector
```

## Manual Installation

If you prefer to install manually:

1. Clone the repository:
   ```
   git clone <repository-url>
   cd windy/telemetry
   ```

2. Create a virtual environment and install dependencies:
   ```
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```

3. Copy the example environment file and adjust as needed:
   ```
   cp .env.example .env
   ```

4. Install as a service (optional). The files in `systemd/` are templates that the install script fills in. It keeps the `.venv` and `.env` you already made:
   ```
   bash install.sh
   ```

## System Requirements

- Python 3.10 or higher
- SQLite 3
- For the AM2320 sensor: I2C interface enabled on your device
- Network connectivity for API access

## Systemd Service Management

These commands are for the default install. With `--collector` or `--api` the service is called `windy-collector.service` or `windy-api.service`. With `--system`, use `sudo systemctl` and `sudo journalctl` without `--user`.

### Check Service Status

```
systemctl --user status windy-telemetry.service
```

### View Service Logs

```
journalctl --user -u windy-telemetry.service -f
```

### Restart Service

```
systemctl --user restart windy-telemetry.service
```

### Stop Service

```
systemctl --user stop windy-telemetry.service
```

## Troubleshooting

### Database Initialization Issues

If you encounter database errors, check:
- The data directory exists and is writable
- SQLite is installed
- The DB_PATH in your .env file is correct

### Sensor Connection Issues

If sensor readings fail:
- Verify I2C is enabled on your device
- Check the sensor address (AM2320_ADDRESS in .env)
- Verify the sensor is properly connected

### Service Not Starting

If the service fails to start:
- Check logs with `journalctl --user -u windy-telemetry.service`
- If you moved the project folder, run `install.sh` again
- Make sure all dependencies are installed correctly 