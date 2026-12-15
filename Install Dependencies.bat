@echo off
echo Installing required packages for MNO Mogpog Photo Watermark Tool...
echo.
python -m pip install -r "%~dp0requirements.txt"
echo.
echo Done. You can close this window and open NutritionWatermark.pyw
pause
