@echo off
cd /d C:\Users\Luke\MeshBeacon

python solar_broadcast.py --channel solar
python weather_broadcast.py --channel weather  