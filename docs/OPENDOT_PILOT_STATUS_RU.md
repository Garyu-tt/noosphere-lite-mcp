# OpenDot × Noosphere: состояние изолированного пилота

Проверено 18 декабря 2026 года. Это отчёт о промежуточном инженерном результате,
а не заявление о запуске 17 агентов в Slack.

## Что подтверждено

- Используется выбранный владельцем `thinkwee/OpenDot`, revision
  `13b15c2378a3dcef1cdc63464f3e92eb347bf8d2`, лицензия MIT.
- В существующем серверном окружении YodaBR подготовлен один отдельный OpenDot
  instance. Новая агентная платформа не создавалась.
- Все 17 исходных credentials импортированы в зашифрованный native OpenDot vault.
  Агенту выделен только его собственный ключ; значения отсутствуют в этом репозитории.
- Настоящий OpenDot `MCPHub` подключился к существующему шлюзу по Streamable HTTP,
  согласовал MCP `2025-11-25`, выполнил health и точно прочитал синтетическую
  заметку. Совпали ID, source, title, content и SHA-256. Модели административный
  каталог инструментов не передавался.
- Процесс пилота запускается без root, в отдельном systemd `RootDirectory`.
  Собственные данные и общий ledger доступны для записи; исходники, зависимости
  и policy — только для чтения. Рабочие репозитории и admin vault не смонтированы.
- Настоящий вызов native OpenDot profile → LiteLLM → OpenRouter
  `liquid/lfm-3-1.7b:free` успешно вернул `NOOSPHERE_OK`: 24 input, 87 output,
  111 total tokens. После теста API аккаунта сообщил нулевой денежный расход и
  один использованный бесплатный запрос.

## Что пока не подтверждено

Slack end-to-end требует установки отдельного тестового Slack app владельцем и
передачи его credentials через защищённый ввод. Подготовлены manifest, importer,
private-channel policy, native startup и проверки идентичности. Сам факт наличия
канала, manifest или токенов не считается успешным Slack тестом.

Первоначальная бесплатная Gemma получила HTTP 429. После паузы оператор явно
выбрал другую подтверждённую бесплатную модель; автоматического fallback не было.
Короткий вызов Liquid прошёл, более длинная синтетическая инженерная проба снова
получила 429. Генерация остановлена, reserved tokens и история отказов сохранены.
Критический разбор решения не запускался. Нельзя считать архитектурные навыки или
взаимное ревью агентов функционально проверенными по одному transport smoke.

17 instances не развёрнуты: действует требование владельца сначала пройти один
настоящий Slack + LiteLLM pilot. Peer messages пока запрещены, потому что исходный
runtime обрабатывал бы их как human input. Коллективный режим требует отдельного
native provenance path, а не только текстовой пометки в prompt.

## Матрица живого preflight

«Каталог» означает полученный HTTP response с моделями. Публичный каталог не
подтверждает credential. «Ключ подтверждён» означает отдельную проверку ключа
или документированного authenticated endpoint; это ещё не proof бесплатной генерации.

| Провайдер | Каталог моделей | Проверка credential | Генерация / причина неактивации |
|---|---:|---|---|
| Gemini API | 50 | Подтверждена | Free/Paid tier проекта и оставшиеся квоты не подтверждены. |
| OpenRouter | 447; 11 free candidates | Подтверждена | Один успешный бесплатный Liquid smoke; дальнейшая проба 429; Slack pending. |
| Cloudflare | Не запрашивался без account ID | Token active | Нужны account ID и подтверждение Workers Free с жёстким пределом. |
| NVIDIA | 33 | Отдельно не доказана | Доступность каталога не устанавливает entitlement и оставшуюся бесплатную квоту. |
| Kilo | 444; 7 free candidates | Публичный каталог | Точная бесплатная модель и credential ещё не проверены генерацией. |
| OpenTyphoon | 7 | Отдельно не доказана | Каталог получен по optional endpoint; генерация не проверена. |
| Requesty | 831; 4 zero-price candidates | Публичный каталог | Нужна проверка account budget и исключения платного маршрута. |
| SEA-LION | 12 | Подтверждена | Account quota и генерация ещё не проверены. |
| AIHubMix | 628; 44 free candidates | Публичный каталог | Trial/remaining quota и генерация ещё не проверены. |
| Ollama | 29 cloud models | Публичный каталог | Локальный Ollama endpoint не обнаружен; Cloud не принят за бесплатный local API. |
| Pollinations | 1 в ответе на free-filter | Подтверждена | У ключа `questPollenOnly=false`; paid-capable key не активирован для генерации. |
| Routeway | 195; 6 free candidates | Публичный каталог | Credential, free-only ограничения и генерация ещё не проверены. |
| Kiwi | Не запрашивался | Не выполнялась | Короткое имя в источнике не устанавливает точный сервис и endpoint. |
| Agnes | Не запрашивался | Не выполнялась | Точный сервис, endpoint и тариф ключа требуют подтверждения. |
| Cohere | 20 | Подтверждена | Не установлено, является ли ключ trial или production. |
| Mistral | 51 | Подтверждена | Наличие моделей не доказывает бесплатный API-доступ данного аккаунта. |
| AionLabs | 6 | Публичный каталог | Не подтверждены free entitlement и account verification. |

Числа — снимок состояния API, не постоянный перечень. Полный каталог может
измениться до следующего развёртывания. Метаданные и специализации в
`integrations/opendot/provider_catalog.json` служат шаблоном, а не live status.

## Реализованные ограничения

- Точный endpoint и `:free` model ID; OpenRouter получает `max_price=0` для
  input/output/request/image и `allow_fallbacks=false`.
- Один HTTP dispatch, без SDK retries и скрытого повторного вызова после ошибки
  streaming. Проверяется реальный сериализованный запрос после LiteLLM.
- SQLite reservation до отправки, общий ledger и ограничения per-provider,
  per-discussion и global. Неопределённый результат блокирует новые запросы;
  операторская сверка не возвращает зарезервированные токены.
- Текущий локальный предел: 1 request/minute, 20/day, output ≤256 tokens,
  100,000 reserved tokens/day, concurrency=1; discussion ≤6 calls / 50,000
  reserved tokens / 15 minutes. Slack thread ≤4 inputs.
- Только заданные workspace/channel/owner, отдельный native thread на Slack
  thread, persistent deduplication, self-ignore и доступный `/stop`.
- Native heartbeat, automations и tools выключены. Секреты проверяются на входе
  и выходе, редактируются до разделения Slack messages на части. Raw SDK DEBUG и
  внешние callback hooks блокируются в пилоте.

Доказательство нулевой цены имеет ограниченный срок. После истечения необходима
новая проверка API, а не автоматическое продление старого timestamp.

## Воспроизводимость и испытания

Патч проверен применением к чистому checkout закреплённого upstream; пять
полученных файлов побайтно совпали с проверенными исходниками. Самостоятельная
платформа, production deploy и изменения двух существующих Dot отсутствуют.

На сервере Python 3.13 final JUnit содержит **133 test cases, 0 failures,
0 errors, 0 skipped**: LLM guard, Slack adapter/base и secure attachment
credentials, включая реальные native vault/SQLite операции с синтетическими
значениями. HTTP в этих regression tests замокан. Живые API/MCP smoke описаны
отдельно выше.

Локальные Noosphere integration tests также прошли. Root-only attachment cases,
недоступные локальному UID, выполнены на сервере; они не выданы за локальный pass.
OCR dependency upstream не поддерживает Python 3.13 и исключена из text-only
server lock. OCR и мультимодальность не входят в доказанные возможности пилота.

Инструкции развёртывания и границы текущего результата:
[`integrations/opendot/README.md`](../integrations/opendot/README.md).
Исследование публичных API, free tiers и ограничений:
[`OPENDOT_PROVIDER_RESEARCH_RU.md`](OPENDOT_PROVIDER_RESEARCH_RU.md).
