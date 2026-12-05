# Native Jetson bridge

Run separately from Website Docker. Default is read-only, no motor publisher.
See [deployment, API contracts and operator safety gates](../docs/hardware-integration.md).

The bridge reuses `backend/app/schemas/robot.py`; minimal deployment copies that
file, `backend/requirements.txt` and this directory with relative paths retained.
Control optionally imports the installed Hardware `dynamuhsim_control` package;
it does not duplicate the ROS navigation stack. No secrets are included.

Use the shared `venv/` at the Website root (the backend uses the same environment):

```bash
# From PBL6/DynamuhSim-Website, after sourcing ROS Jazzy and the robot workspace:
python3 -m venv --system-site-packages venv
venv/bin/python -m pip install -r jetson_bridge/requirements.txt
# Configure the private bridge token and bind address as documented above, then:
venv/bin/python -m jetson_bridge.service
```
