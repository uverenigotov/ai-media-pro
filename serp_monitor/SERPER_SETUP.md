# Устаревшая инструкция: Serper / SerpApi

Штатная архитектура Змеелова переведена на единый XMLstock для Google и Яндекса.

**Не подключайте Serper или SerpApi для нового сбора.** Эти адаптеры сохранены в исходниках для совместимости и истории, но текущая конфигурация провайдера принимает только XMLstock.

Используйте актуальную инструкцию:

- `XMLSTOCK_SETUP.md` — общие настройки Google и Яндекса;
- общие секреты `XMLSTOCK_USER_ID` и `XMLSTOCK_API_KEY`;
- Google endpoint: `https://xmlstock.com/google/json/`;
- Яндекс Live endpoint: `https://xmlstock.com/yandexlive/json/`.

Старые `SERPER_API_KEY`, `SERPAPI_API_KEY` и `GOOGLE_SERP_PROVIDER=serper/serpapi` не нужны. Старые значения `GOOGLE_SERP_PROVIDER=serper/serpapi` игнорируются и не переключают источник. Для ясности эту переменную можно удалить.

Планировщик использует общий лимит и дневной бюджет XMLstock для обеих поисковых систем. При ошибке баланса или лимита он останавливает запросы и не переключается на платный альтернативный сервис.
