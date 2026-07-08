@echo off
cd /d C:\Users\Luke\MeshBeacon

python wdtn_news_broadcast.py --channel daytonnews --count 5
python calendar_broadcast.py --calendar daraclubhouse@gmail.com --channel dara
python npr_news_broadcast.py --channel news --count 5 --feed us 
python finance_broadcast.py --channel finance
python gas_broadcast.py --channel gas