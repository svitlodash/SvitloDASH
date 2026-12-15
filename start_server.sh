#!/bin/bash
# Запускає локальний сервер для додатку (Cordova / браузер) у фоновому режимі.
# Після запуску додаток підключиться до http://localhost:5678/

nohup python3 serve.py 5678 > server.log 2>&1 &
echo "Сервер запущено у фоні (PID: $!)"
echo "Логи: server.log"
echo "Доступ: http://localhost:5678/"
