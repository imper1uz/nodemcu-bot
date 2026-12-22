# nodemcu-bot

Telegram-бот + небольшой Flask API для мониторинга температуры с NodeMCU (ESP8266 + DS18B20).

## Возможности
- Telegram-кнопки и команды: /start /temp /status /refresh /graph /stats /history /help /alerts /howto /users
- Опрос датчика NodeMCU по HTTP JSON
- SQLite-история измерений и состояние уведомлений
- Графики за 24ч / 7д / 30д
- Статистика (min/max/avg) за 24ч / 7д / 30д
- Уведомления: устаревание данных/восстановление, резкое изменение, порог холода, ежедневный отчёт
- Подписка/отписка на уведомления (/alerts on|off)
- Flask endpoints: /, /health, /api/info, /api/stats, /api/history, /graph.png

## Установка
`ash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env
# заполните .env
./venv/bin/python mcu_bot.py
`

## Systemd
См. 
odemcu-bot.service.example.

## Безопасность
- Не коммитьте .env, токены и базы данных (*.db).
- Если токен когда-либо попадал в код/чат, перевыпустите его в BotFather.
