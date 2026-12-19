# "dalpr": the camera's commands as the alpr user (dalpr status, dalpr drives, dalpr gps-check, ...).
alias dalpr='sudo -u alpr env ALPR_HOME=/var/lib/alpr-device LG_WD=/var/lib/alpr-device PYTHONPATH=/opt/alpr-device/current /opt/alpr-device/.venv/bin/python -m device'
