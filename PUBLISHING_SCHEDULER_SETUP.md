# AI MEDIA PRO: отдельный процесс планировщика публикаций

## Что делает планировщик

Отдельный процесс каждые 30 секунд проверяет общую Neon PostgreSQL очередь Publishing:
- Telegram: отправляет наступившие задания через отдельного Publishing-бота.
- VK: публикует текстовые задания через токен сообщества; для фото/видео дополнительно использует сохранённую зашифрованную авторизацию VK ID и Yandex Bridge при удалённом хранении медиа.
- Instagram и Google Business не отправляются этим процессом: они заранее передаются в календарь Metricool из интерфейса Publisher. Их подтверждение проверяется отдельно в Metricool.

Команда запуска: python -m publishing.scheduler
Однократный диагностический цикл: python -m publishing.scheduler --once

## Обязательные переменные окружения отдельного worker

Секреты из Streamlit Cloud автоматически не передаются в другой сервис. Их нужно добавить в защищённые Environment Variables выбранного worker-хостинга:

- DATABASE_URL — тот же Neon PostgreSQL, который использует приложение.
- PUBLISHING_TELEGRAM_BOT_TOKEN и PUBLISHING_TELEGRAM_CHAT_ID — отдельный Publishing-бот и канал.
- SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN — отдельный токен сообщества VK с правом публикации на стене.
- SOCIAL_CONNECTOR_VK_COMMUNITY_ID — числовой ID сообщества VK; нужен для загрузки фото/видео.
- SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY — тот же ключ Fernet, которым уже зашифрованы VK ID токены в Neon.
- SOCIAL_CONNECTOR_VK_EXPECTED_USER_ID — ID профиля VK ID, по умолчанию 69001940.
- PUBLISHING_STORAGE_PROVIDER=yandex_disk, если медиа хранится на Яндекс Диске.
- PUBLISHING_YANDEX_BRIDGE_URL и PUBLISHING_YANDEX_BRIDGE_API_KEY — действующие параметры Yandex Bridge при использовании Яндекс Диска.
- PUBLISHING_WORKER_INTERVAL_SECONDS=30 — интервал проверки (не менее 5 секунд).
- PUBLISHING_DB_PATH и PUBLISHING_MEDIA_DIR — локальные пути, если они используются выбранной конфигурацией.

Не помещайте значения секретов в GitHub, код или журналы. Не меняйте ключ шифрования VK: worker должен расшифровывать уже сохранённые токены тем же ключом.

## Безопасность очереди

- Worker не запускается внутри Streamlit и не зависит от активности браузера.
- Он использует ту же Neon БД, что и приложение; локальная SQLite отдельного сервиса не подходит.
- Просроченная блокировка задания переводит его в failed с кодом WORKER_LEASE_EXPIRED, а не автоматически возвращает в очередь. Это предотвращает повторную отправку после сбоя с неопределённым ответом.
- Неопределённые ответы Telegram/VK не повторяются автоматически. Сначала проверьте соответствующую площадку.
- Запланированные Instagram и Google Business передаются в Metricool из Publisher; worker не дублирует их отправку.

## Развёртывание

Нужен отдельный постоянно работающий Python worker-процесс с доступом к общей Neon БД и перечисленным секретам. Streamlit Cloud Secrets недоступны этому процессу автоматически. Перед созданием отдельного сервиса проверьте тариф и возможную стоимость хостинга; код не создаёт платную инфраструктуру и не меняет действующее Streamlit-приложение.

После настройки выполните python -m publishing.scheduler --once, затем проверьте логи и тестовую публикацию. Не используйте реальные публикации для первого теста без отдельного подтверждения.

## Вариант запуска без отдельного Render worker

В default branch main добавлен GitHub Actions workflow, который раз в 5 минут запускает однократный цикл планировщика из рабочей ветки feature/ai-media-pro-integrated-publishing. Он выключен по умолчанию.

Чтобы включить:
1. Откройте GitHub → Settings → Secrets and variables → Actions.
2. В Repository variables добавьте PUBLISHING_SCHEDULER_ENABLED со значением true.
3. Добавьте Repository secrets:
   - PUBLISHING_DATABASE_URL — тот же Neon DATABASE_URL, что используется приложением.
   - PUBLISHING_TELEGRAM_BOT_TOKEN.
   - PUBLISHING_TELEGRAM_CHAT_ID.
   - SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN.
   - SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY — тот же действующий ключ шифрования VK ID.
   - PUBLISHING_YANDEX_BRIDGE_API_KEY — если медиа хранится на Яндекс Диске.
4. Добавьте Repository variables:
   - SOCIAL_CONNECTOR_VK_COMMUNITY_ID — числовой ID сообщества VK.
   - SOCIAL_CONNECTOR_VK_EXPECTED_USER_ID — обычно 69001940.
   - PUBLISHING_STORAGE_PROVIDER — yandex_disk, если используется Яндекс Диск.
   - PUBLISHING_YANDEX_BRIDGE_URL — действующий URL Yandex Bridge из настроек приложения.
5. В Actions откройте AI MEDIA PRO scheduled Publishing и запустите workflow вручную. Сначала убедитесь, что в очереди нет нежелательных заданий.

Пока PUBLISHING_SCHEDULER_ENABLED не установлен в true, job пропускается и никакие публикации не отправляются. Не переносите секреты в открытые файлы или сообщения.
