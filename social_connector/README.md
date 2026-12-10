# AI MEDIA PRO Social Connector

## Назначение первого этапа

social_connector/ — общий слой обнаружения адаптеров и проверки состояния подключений к социальным площадкам. Он создаётся как модуль внутри существующего репозитория uverenigotov/ai-media-pro и подключается к расширенному планеру.

## Границы ответственности

Social Connector не создаёт вторую очередь, планировщик, хранилище медиа, журнал доставки или отдельное Streamlit-приложение. Этими функциями продолжает владеть существующий пакет publishing/.

- publishing/queue.py — очередь и lease задач.
- publishing/worker.py — существующий явный Telegram worker.
- publishing/telegram.py — существующий Telegram Bot API адаптер.
- publishing/store.py и publishing/media_store.py — данные и медиа Publishing.
- media_library.py и Yandex Disk Bridge остаются самостоятельными действующими компонентами; Connector не меняет их и не копирует их секреты.

## Реализовано сейчас

- Реестр площадок с ID, совместимыми с publishing.store.PLATFORMS.
- Разделение режимов: direct_publish, connection_check_only, manual_handoff, planned.
- Проверка наличия отдельных секретов Telegram и VK без сетевого запроса.
- Явная read-only проверка Telegram через существующий Publishing adapter.
- VK ID OAuth 2.1 Authorization Code + PKCE: создание state/code_verifier, обмен code на access/refresh tokens, обновление пары токенов и получение user_info.
- Проверка ID личного профиля VK ID: принимается только профиль Parfilov Tu (ID 69001940).
- Токены VK ID и одноразовые параметры callback хранятся только в памяти процесса приложения (это позволяет callback работать при открытии новой вкладки); после перезапуска процесса потребуется повторный вход. В Git, URL, браузерное хранилище и UI токены не записываются.
- Read-only проверка VK API через users.get или groups.getById; автоматическая публикация VK ещё не реализована.
- Статусы площадок отображаются в разделе «Публикации и Рассылка» расширенного планера.

## Не реализовано и не включено

- VK wall.post и загрузка медиа.
- Meta / YouTube / TikTok / Pinterest / LinkedIn / Google Business API-адаптеры.
- Долговременное защищённое хранение OAuth-токенов между перезапусками приложения.
- Личный VK inbox и личная публикация на стене через VK API.
- Новый worker или автоматический запуск публикаций.
- Реальные публикации из этого модуля.
- MCP/API для внешних AI-клиентов.

## Безопасность и расходы

- Секреты не записываются в Git и не возвращаются функциями реестра.
- Telegram использует только существующие PUBLISHING_TELEGRAM_BOT_TOKEN и PUBLISHING_TELEGRAM_CHAT_ID; ремонтный Telegram-бот не подхватывается.
- Legacy read-only API check читает SOCIAL_CONNECTOR_VK_ACCESS_TOKEN; необязательные SOCIAL_CONNECTOR_VK_GROUP_ID и SOCIAL_CONNECTOR_VK_API_VERSION позволяют проверить конкретное сообщество и переопределить версию API.
- VK ID использует публичный client ID приложения 54734622 (можно переопределить SOCIAL_CONNECTOR_VK_CLIENT_ID), redirect URI по умолчанию https://ai-media-pro-integrated-publishing.streamlit.app/ (можно переопределить SOCIAL_CONNECTOR_VK_REDIRECT_URI) и scope vkid.personal_info (можно переопределить SOCIAL_CONNECTOR_VK_SCOPE).
- Redirect URI должен быть зарегистрирован в настройках Web-приложения VK ID и точно совпадать с адресом возврата.
- Вход VK ID не требует передачи client secret в PKCE-потоке. Одноразовые state и code_verifier хранятся в серверной памяти процесса не более 10 минут и удаляются после callback; access/refresh tokens остаются только в памяти процесса и не сохраняются в браузере или репозитории.
- Чтение состояния не выполняет сетевых запросов.
- Сеть вызывается только после явного нажатия кнопки проверки.
- Платные API и сервисы не добавляются.
- Реальная отправка остаётся в существующем Publishing worker и требует отдельного разрешения владельца.

## Следующие этапы

1. Проверить VK credentials и права read-only.
2. Реализовать VK wall.post и загрузку медиа только после отдельной проверки типа токена и прав wall.
3. Подключать остальные платформы по одной после проверки официальных API, типов аккаунтов, разрешений и бесплатных ограничений.
4. Добавлять безопасное управление OAuth-токенами без хранения секретов в репозитории или SQLite.

