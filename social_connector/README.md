# AI MEDIA PRO Social Connector

## Назначение первого этапа

social_connector/ — общий слой обнаружения адаптеров и проверки состояния подключений к социальным площадкам. Он создаётся как отдельный модуль внутри существующего репозитория uverenigotov/ai-media-pro.

## Границы ответственности

Social Connector не создаёт вторую очередь, планировщик, хранилище медиа, журнал доставки или отдельное Streamlit-приложение. Этими функциями продолжает владеть существующий пакет publishing/.

- publishing/queue.py — очередь и lease задач.
- publishing/worker.py — существующий явный Telegram worker.
- publishing/telegram.py — существующий Telegram Bot API адаптер.
- publishing/store.py и publishing/media_store.py — данные и медиа Publishing.
- media_library.py и Yandex Disk Bridge остаются самостоятельными действующими компонентами; Connector не меняет их и не копирует их секреты.

## Реализовано сейчас

- Реестр площадок с ID, совместимыми с publishing.store.PLATFORMS. Pinterest и LinkedIn пока не включены в реестр: их ID ещё отсутствуют в разрешённом списке очереди Publishing.
- Честное разделение режимов: direct_publish, connection_check_only, manual_handoff, planned.
- Проверка наличия отдельных секретов Telegram и VK без сетевого запроса.
- Явная read-only проверка Telegram через существующий verify_telegram_connection.
- Read-only проверка VK через users.get или groups.getById; автоматическая публикация VK ещё не реализована.
- Для остальных площадок пока не заявляется прямое подключение.

## Не реализовано и не включено

- VK wall.post и загрузка медиа; текущая VK-реализация только проверяет доступ.
- Meta / YouTube / TikTok / Pinterest / LinkedIn / Google Business API-адаптеры.
- OAuth-поток, управление аккаунтами и хранилище токенов.
- Новый worker или автоматический запуск публикаций.
- Реальные публикации из этого модуля.
- MCP/API для внешних AI-клиентов.

## Безопасность и расходы

- Секреты не записываются в Git и не возвращаются функциями реестра.
- Telegram использует только существующие PUBLISHING_TELEGRAM_BOT_TOKEN и PUBLISHING_TELEGRAM_CHAT_ID; ремонтный Telegram-бот не подхватывается.
- VK читает только SOCIAL_CONNECTOR_VK_ACCESS_TOKEN; необязательные SOCIAL_CONNECTOR_VK_GROUP_ID и SOCIAL_CONNECTOR_VK_API_VERSION позволяют проверить конкретное сообщество и переопределить версию API.
- Импорт модуля и чтение состояния не выполняют сетевых запросов.
- Сеть вызывается только при явном verify_connection("telegram") или verify_connection("vk").
- Платные API и сервисы не добавляются.
- Реальная отправка остаётся в существующем Publishing worker и требует отдельного разрешения владельца.

## Следующие этапы

1. Добавить тестируемый общий интерфейс адаптера, не дублируя очередь Publishing.
2. Реализовать VK wall.post и загрузку медиа только после подтверждения типа токена, прав wall и отдельного разрешения на тестовую публикацию.
3. Подключать остальные платформы по одной после проверки официальных API, типов аккаунтов, разрешений и бесплатных ограничений.
4. Добавить безопасное управление OAuth-токенами только после выбора места хранения и модели доступа; не сохранять токены в SQLite/репозитории.
5. Подключить реестр к существующему разделу «Публикации и Рассылка» без второго приложения и без изменения схемы posts.

## Использование

Импортируйте list_platforms, get_connection_state и verify_connection из social_connector.

- list_platforms() возвращает перечень платформ и их фактический уровень готовности.
- get_connection_state("telegram") и get_connection_state("vk") проверяют наличие настроек без сетевого запроса.
- verify_connection("telegram") и verify_connection("vk") выполняют read-only проверки только при явном вызове.

## Источник VK API

Текущая версия схемы VK API в официальном репозитории VKCOM/vk-api-schema — 5.199. Схема указывает, что users.get и groups.getById принимают user/group/service access tokens; wall.post в схеме помечен как метод только для user access token. Поэтому проверка подключения отделена от будущей публикации.

Источник: https://github.com/VKCOM/vk-api-schema
