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
- VK ID OAuth 2.1 Authorization Code + PKCE используется только для подтверждения личного профиля (vkid.personal_info). Он не считается разрешением на загрузку медиа VK API.
- Отдельная пользовательская VK API OAuth Authorization Code авторизация получает user access token с разрешениями photos,video; токен проверяется через users.get и хранится отдельно от VK ID и токена сообщества.
- Проверка ID личного профиля VK ID: принимается только профиль Parfilov Tu (ID 69001940).
- Одноразовые параметры VK ID и VK API OAuth хранятся в памяти процесса приложения не более 10 минут; access/refresh tokens VK ID и отдельный пользовательский VK API-токен при настроенном Neon хранятся зашифрованно в разных таблицах. Секреты и токены не записываются в Git и не отображаются в UI.
- Read-only проверка VK API через users.get или groups.getById; явная ручная публикация VK через wall.post и загрузка фото/видео пользовательским API-токеном.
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
- VK ID использует публичный client ID приложения 54734622 (можно переопределить SOCIAL_CONNECTOR_VK_CLIENT_ID), redirect URI по умолчанию https://ai-media-pro-integrated-publishing.streamlit.app/ (можно переопределить SOCIAL_CONNECTOR_VK_REDIRECT_URI) и только scope vkid.personal_info (можно переопределить SOCIAL_CONNECTOR_VK_SCOPE).
- Пользовательский токен VK API для медиа использует отдельные Secrets SOCIAL_CONNECTOR_VK_API_CLIENT_ID и SOCIAL_CONNECTOR_VK_API_CLIENT_SECRET; redirect URI можно задать через SOCIAL_CONNECTOR_VK_API_REDIRECT_URI, иначе используется общий VK redirect URI. Приложение должно поддерживать VK API user Authorization Code Flow и предоставлять разрешения photos и video. Для нового VK ID-only приложения классический OAuth endpoint может быть недоступен; в этом случае нужен OAuth-capable VK API app. Токен хранится в отдельной таблице Neon social_connector_vk_api_user_tokens, зашифрован Fernet-ключом SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY.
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



## Восстановление пользовательской авторизации VK API для медиа

В Publisher VK ID и VK API user OAuth разделены намеренно:

- VK ID подтверждает профиль владельца и не используется как доказательство разрешений photos/video.
- VK API user OAuth выдаёт пользовательский ключ, необходимый для photos.getWallUploadServer, photos.saveWallPhoto и video.save.
- Токен сообщества остаётся отдельным и используется только для wall.post.

Если в Streamlit Secrets уже задан SOCIAL_CONNECTOR_VK_ACCESS_TOKEN, Publisher сначала позволяет проверить его как пользовательский токен ожидаемого профиля 69001940 и повторно использовать его для медиа. Если он не подходит или отсутствует, для нового входа задайте:
- SOCIAL_CONNECTOR_VK_API_CLIENT_ID — ID приложения, которое поддерживает VK API user Authorization Code Flow. Если приложение то же самое, что и VK ID, его можно не дублировать, но обязательно проверьте поддержку старого API OAuth.
- SOCIAL_CONNECTOR_VK_API_CLIENT_SECRET — защищённый ключ приложения.
- SOCIAL_CONNECTOR_VK_API_REDIRECT_URI — необязательный отдельный redirect URI; по умолчанию общий адрес Publisher.

Redirect URI должен быть зарегистрирован в настройках VK-приложения и точно совпадать с адресом в Secrets. Publisher запрашивает только photos,video,offline, проверяет ID пользователя через users.get (ожидается ID 69001940) и сохраняет токен в отдельную зашифрованную таблицу Neon. Если VK отклоняет классический OAuth для данного приложения, создайте/используйте приложение, которому VK разрешает пользовательский API OAuth, и задайте его ID и secret в двух отдельных Secrets выше.

Тест проверки фотографии вызывает только photos.getWallUploadServer: файл не загружается и публикация не создаётся. Видео проверяется фактическим методом video.save только во время явной публикации выбранного задания.
