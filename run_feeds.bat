@echo off
cd /d C:\Users\Luke\MeshBeacon

python ohio_sports_broadcast.py --channel ohiosports
python wdtn_news_broadcast.py --channel daytonnews --count 10
python calendar_broadcast.py --calendar daraclubhouse@gmail.com --channel dara
python npr_news_broadcast.py --channel news --count 10 --feed us 
python sports_broadcast.py --channel sportscores 
python solar_broadcast.py --channel solar
python skywarn_broadcast.py --zip 45458 --radius 50 --channel skywarn --send-clear 
python weather_broadcast.py --channel weather 

pause 