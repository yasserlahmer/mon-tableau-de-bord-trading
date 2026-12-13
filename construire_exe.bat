@echo off
rem Construit dist\MonTableauTrading.exe (Windows). Il faut Python 3.8+ et : python -m pip install pyinstaller
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean --onefile --windowed --icon icone.ico --name MonTableauTrading ^
  --add-data "index.html;." --add-data "icone.png;." ^
  --add-data "dts/LICENSE;dts" ^
  --add-data "dts/trader-scanner/scan.py;dts/trader-scanner" ^
  --add-data "dts/trader-entry/entry.py;dts/trader-entry" ^
  --add-data "dts/trader-exit/exit.py;dts/trader-exit" ^
  --add-data "dts/trader-news/news.py;dts/trader-news" ^
  --hidden-import argparse --hidden-import csv --hidden-import copy --hidden-import decimal ^
  --hidden-import email.utils --hidden-import gzip --hidden-import hashlib --hidden-import math ^
  --hidden-import random --hidden-import shutil --hidden-import statistics --hidden-import tempfile ^
  --hidden-import xml.etree.ElementTree --hidden-import zipfile --hidden-import runpy ^
  app.py
