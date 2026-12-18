# OpenDot: исследование API, бесплатных режимов и границ интеграции

> **Архив первоначального исследования R01.** Этот документ сохраняет состояние до проверки пользовательских ключей и последующих испытаний. Идентичность Kiwi/Agnes позднее подтверждена владельцем; восемь подключений проверены в R03. Текущие результаты, ограничения и причины блокировок находятся в [OPENDOT_PILOT_STATUS_RU.md](OPENDOT_PILOT_STATUS_RU.md). Нижеописанные предварительные гипотезы не являются разрешением на генерацию или действующей конфигурацией.

Дата проверки публичной документации: **18 декабря 2026**, Europe/Kyiv.

Статус проверки подключений: **текущая авторизация, типы ключей, аккаунты,
балансы, доступность моделей для конкретных ключей и inference не проверены**.
В этом исследовании не использовались секреты и не выполнялись платные
запросы. Указанные ограничения взяты из документации; реальные ограничения
аккаунта и ответы API могут быть строже. Название в исходной конфигурации
не заменяет проверку домена поставщика.

Документ покрывает Ollama, Pollinations, Routeway, Kiwi, Agnes, Cohere,
Mistral, AionLabs и требования Slack. Общий реестр 17 провайдеров находится
в `integrations/opendot/provider_catalog.json`. Этот файл — исследование,
а не разрешение включить inference или свидетельство успешного теста.

## Правило бесплатного запуска

Наличие API-ключа, успешная авторизация или доступный каталог моделей сами
по себе не доказывают бесплатность генерации. До первого запроса необходимо
подтвердить точный endpoint, модель, тип ключа/аккаунта и механизм запрета
платного потребления. Неопределённость означает блокировку генерации.

Практические ограничения адаптера:

- Разрешать только подтверждённые endpoints и явный список моделей.
- Запрещать автоматический переход на платную модель, платный fallback,
  серверный поиск, исполнение инструментов и делегирование другим агентам.
- Учитывать стоимость входа, выхода, reasoning, cache и дополнительных услуг.
- Сохранять локальный лимит запросов и токенов даже при наличии free quota.
- При 401/403/402 прекращать вызовы; при 429 учитывать `Retry-After`, не
  обходить общую квоту ротацией ключей и аккаунтов.
- Не выводить API-ключи в журнал, Slack, prompts, диагностику или Git.
- Считать бесплатные квоты общими с другими клиентами того же аккаунта,
  если поставщик не документирует отдельную квоту ключа.

## 1. Ollama

| Параметр | Значение |
| --- | --- |
| Локальный native API | `http://localhost:11434/api` |
| Локальный OpenAI-compatible API | `http://localhost:11434/v1` |
| Native chat | `POST /api/chat` |
| Каталог локальных моделей | `GET /api/tags` |
| Cloud native API | `https://ollama.com/api` |
| Cloud OpenAI-compatible API | `https://ollama.com/v1` |
| Cloud catalogue | `GET https://ollama.com/api/tags` |
| Авторизация | Local не требует ключа; cloud использует Bearer |

Текущая cloud pricing описывает оплату за токены и credits. Поэтому наличие
ключа Ollama Cloud не является основанием считать генерацию бесплатной.
Под пользовательское требование нулевой API-стоимости подходит уже
развёрнутый локальный inference на выделенном оборудовании. Затраты
оборудования и электричества этим утверждением не оцениваются.

Для локального режима необходимо отключить облачные возможности или
проверять тип модели; cloud aliases, в том числе `:cloud`, не должны
попадать в разрешённый список. Loopback-адрес является примером конфигурации,
а не утверждением о наличии Ollama на сервере Ноосферы.

Источники: [Pricing](https://ollama.com/pricing),
[API introduction](https://github.com/ollama/ollama/blob/main/docs/api/introduction.mdx),
[OpenAI compatibility](https://github.com/ollama/ollama/blob/main/docs/api/openai-compatibility.mdx),
[Cloud](https://github.com/ollama/ollama/blob/main/docs/cloud.mdx).

## 2. Pollinations

| Параметр | Значение |
| --- | --- |
| OpenAI-compatible base | `https://gen.pollinations.ai/v1` |
| Chat | `POST /v1/chat/completions` |
| Авторизация | `Authorization: Bearer` |
| Бесплатный текстовый каталог | `GET https://gen.pollinations.ai/v1/models?free=true&category=text&agent=false&source=official` |
| Дополнительные каталоги | `/models`, `/text/models` с теми же фильтрами |
| Проверка ключа без inference | `GET /account/key` |
| Баланс и учёт | `GET /account/balance`, `GET /account/key/usage` |

Фильтр `free=true` выбирает модели с нулевыми ценами без дополнительных
сборов, исключая agents и paid-only модели. Указанные лимиты — 20 запросов
в минуту и 2 000 за скользящие 24 часа на аккаунт. Бесплатным запросам
требуется положительный разрешённый Quest/paid balance, хотя сами они
баланс не расходуют. У конкретной модели может быть более низкий лимит.

Для исключения расхода купленных средств нужен ключ с ограничением
Quest-only, точный список разрешённых моделей и отсутствие платных
инструментов/fallback. Каталог предупреждает, что цена может измениться
перед запросом; одной предварительной проверки `free=true` недостаточно
для жёсткого запрета платных списаний. Необходимо проверить ограничения
самого ключа. Если Quest balance заблокирован, не выполнять покупку ради
разблокирования: это отдельное действие владельца.

Источники: [Models](https://gen.pollinations.ai/docs/tag/models),
[Account](https://gen.pollinations.ai/docs/tag/account),
[Authentication](https://gen.pollinations.ai/docs/tag/authentication),
[Text](https://gen.pollinations.ai/docs/tag/text),
[Help](https://enter.pollinations.ai/help).

## 3. Routeway

| Параметр | Значение |
| --- | --- |
| Base | `https://api.routeway.ai/v1` |
| Chat | `POST /v1/chat/completions` |
| Каталог | публичный `GET /v1/models` |
| Авторизация chat | Bearer |
| Бесплатные модели | только точные ID с суффиксом `:free` |

Каталог предоставляет доступность, capabilities и цены входа/выхода.
Free-модели документированы как полностью бесплатные по токенам; модель
без `:free` относится к платному маршруту. Не использовать автоматический
переход на такой ID при отказе бесплатной модели.

В документации есть противоречие: страница rate limits указывает **5 RPM
и 200 RPD**, а страница models — 20 RPM и 200 RPD. Для интеграции следует
выбрать 5 RPM и принимать более строгие ограничения из ответа сервера.
Превышение бесплатной квоты возвращает 429. Не подключать server tools
и PAYG fallback без отдельного подтверждения их стоимости.

Источники: [Models/schema](https://docs.routeway.ai/getting-started/models.md),
[Rate limits](https://docs.routeway.ai/getting-started/rate-limits.md),
[Billing](https://docs.routeway.ai/getting-started/billing.md).

## 4. Kiwi

**Идентичность не подтверждена исходной таблицей.** Найден официальный
сервис LLM.kiwi, соответствующий названию; это кандидат для сверки,
а не разрешение отправлять ему пользовательский ключ.

| Параметр кандидата | Значение |
| --- | --- |
| Base | `https://api.llm.kiwi/v1` |
| Chat | `POST /v1/chat/completions` |
| Каталог | `GET /v1/models` |
| Авторизация | Bearer |
| Начальная модель в документации | `auto` |
| Специализированная модель | `hrllm`, хорватский язык |

Документация указывает бесплатный доступ без банковской карты. Численные
квоты намеренно не закреплены: источником текущего лимита считаются
headers и ошибки API. Требуются ограниченная параллельность, timeout,
bounded retry и обработка 429. Поля `usage` содержат число входных,
выходных и общих токенов. Никакой конкретный ключ не проверялся.

Источники: [Introduction](https://docs.llm.kiwi/),
[Limits and pricing](https://docs.llm.kiwi/limits).

## 5. Agnes

**Идентичность также необходимо сверить с таблицей.** Кандидат — Agnes AI
с международным endpoint `https://apihub.agnes-ai.com/v1`, Bearer auth и
OpenAI-compatible `POST /v1/chat/completions`.

Текущий quickstart использует **`agnes-3.0-flash`**. Старые примеры
в официальном GitHub с `agnes-2.0-flash`/`agnes-2.5-flash` нельзя считать
актуальным default. Стабильный API обнаружения моделей в изученной
официальной документации не подтверждён; отсутствие `/models` не следует
ошибочно трактовать как отказ chat API.

Pricing документирует нулевые цены input/cache/output для текущего
`agnes-3.0-flash` в **default user trial**. Для **Agent Plan** бесплатные
промоакции моделей не применяются: расход конвертируется по list price.
Следовательно, неизвестный key type означает блокировку inference.
Самостоятельно активировать подписку или менять тип ключа нельзя.

Исторический GitHub reference от июня 2026 указывал 30 public RPM/20
executable RPM для бесплатных текстовых ключей. Это не подтверждённая
текущая квота; для первого теста достаточно одного ограниченного запроса
после проверки типа ключа. Harness, sandbox и tool execution имеют
отдельную тарификацию и должны оставаться отключёнными.

Источники: [Overview](https://agnes-ai.com/en/docs/overview),
[Quickstart](https://agnes-ai.com/en/docs/quickstart),
[Pricing](https://agnes-ai.com/en/docs/pricing),
[Исторический quota reference](https://github.com/AgnesAI-Labs/AgnesAI-Models/blob/main/docs/TOKEN_PLAN_FAQ.md).

## 6. Cohere

| Параметр | Значение |
| --- | --- |
| Native chat | `POST https://api.cohere.com/v2/chat` |
| Native catalogue | `GET https://api.cohere.com/v1/models` |
| OpenAI-compatible base | `https://api.cohere.ai/compatibility/v1` |
| Авторизация | Bearer |
| Пример текущей модели в docs | `command-a-plus-05-2026` |

Каталог использует `models[].name`, содержит supported endpoints,
deprecation и context length; необходимо учитывать пагинацию. Для выбора
агента нужна доступная ключу неустаревшая модель с endpoint chat.

Trial keys бесплатны; для chat документировано 20 RPM и общий trial cap
1 000 API calls/month. Production keys платные. Evaluation keys бесплатны,
но выдаются Cohere отдельно. Тип ключа нельзя определять по успешному
списку моделей или предполагать по названию переменной. Проверка
конкретного trial/evaluation entitlement является предварительным условием
генерации. Native API и compatibility endpoint должны нормализовать
ответ в один внутренний формат, сохраняя usage и provider error.

Источники: [Key types/rate limits](https://docs.cohere.com/v2/docs/rate-limits),
[Compatibility API](https://docs.cohere.com/docs/compatibility-api),
[List Models](https://docs.cohere.com/v2/reference/list-models).

## 7. Mistral

Base: `https://api.mistral.ai/v1`; Bearer auth;
`POST /v1/chat/completions`; `GET /v1/models` перечисляет доступные ключу
модели и их capabilities.

Текущая основная документация явно исключает API usage из Free mode.
Генерация в этом режиме возвращает **HTTP 402, code 2314**, пока не
подключены prepaid PAYG или план с API usage. При этом Help Center ещё
содержит описание free testing, противоречащее основной документации.

Рекомендуемый статус до проверки конкретного аккаунта:
`blocked_free_api_unavailable`. Нельзя автоматически расходовать включённые
платные credits или отправлять «маленькую проверку» ключом неизвестного
плана. Если у аккаунта обнаружится отдельный бесплатный entitlement,
его условия и запрет paid overage нужно зафиксировать отдельно.

Источники: [Usage limits](https://docs.mistral.ai/admin/billing-usage/usage-limits),
[Models API](https://docs.mistral.ai/api/endpoint/models),
[Противоречащий Help Center](https://help.mistral.ai/en/articles/698531-why-am-i-hitting-api-rate-limits-and-how-do-i-increase-them).

## 8. AionLabs

| Параметр | Значение |
| --- | --- |
| Base | `https://api.aionlabs.ai/v1` |
| Chat | `POST /v1/chat/completions` |
| Каталог | публичный `GET /v1/models` |
| Авторизация | Bearer; также допускается префикс `Api-Key` |
| Примеры моделей | `aion-labs/aion-3.5`, `aion-labs/aion-3.5-mini` |

Free tier документирует **15 RPM, 20 000 TPM и 20 000 tokens/day**.
Новым аккаунтам для активации free allowance требуется verification карты;
поставщик утверждает, что проверка не списывает деньги. До активации
запросы возвращают 403 permission_error. Это отдельное действие владельца,
а не повод обходить проверку или пополнять баланс. Старые аккаунты могут
сохранять доступ без неё.

Публичный список моделей не доказывает авторизацию или тип тарифа.
Платный аккаунт не следует автоматически считать free tier. До проверки
его состояния разрешены только диагностические операции, не вызывающие
генерацию и не изменяющие биллинг.

Источники: [Rate limits](https://api.aionlabs.ai/docs/rate-limits/),
[API reference](https://api.aionlabs.ai/docs/api-reference/),
[Models](https://api.aionlabs.ai/docs/models/).

## 9. Slack: identities и минимальные разрешения

Slack Free допускает до 10 сторонних или custom apps. Поэтому 17 отдельных
Slack app/bot identities могут не поместиться в существующий workspace.
Нельзя освобождать места удалением двух Dot или иных работающих apps.
Текущий тариф и заполнение workspace в этом исследовании не проверялись.

Для независимых бот-пользователей нужны отдельные установленные apps.
Установленная app имеет bot identity и bot token workspace. Если отдельные
apps недоступны, одна новая тестовая app может публиковать ответы
17 логических агентов с раздельным серверным контекстом. Имя провайдера
должно быть явно видно. `chat:write.customize` позволяет менять имя и
аватар сообщения, но не создаёт независимые Slack accounts.

| Возможность | Минимальная соответствующая настройка |
| --- | --- |
| Публикация | `chat:write` |
| События упоминания | `app_mentions:read`, `app_mention` |
| Приватная тестовая дискуссия | `groups:history`, `message.groups`, membership только тестового канала |
| Socket Mode | отдельный app-level token с `connections:write` |
| Кастомные имена/аватары одной app | дополнительно `chat:write.customize` |
| Создание private test channel | provisioning identity с `groups:write`, `is_private=true` |
| Приглашение ботов | член канала с применимым `groups:write.invites` или `groups:write` |

Права provisioning не нужны постоянно работающим агентам. Вместо
подписки всех агентов на все события можно использовать существующий
диспетчер: он читает разрешённую тестовую беседу, выдаёт отдельный context
и публикует ответы. `team_id`, `channel_id`, run/thread ID, число ходов,
суммарные токены и deadline проверяются сервером. Содержимое обсуждения
может быть свободным; каждое bot event не должно автоматически запускать
новую неограниченную дискуссию.

Источники: [Slack Free limits](https://slack.com/help/articles/115002422943-Usage-limits-for-free-workspaces),
[Bot/app tokens](https://docs.slack.dev/tools/bolt-js/creating-an-app/),
[Custom identity scope](https://docs.slack.dev/reference/scopes/chat.write.customize),
[message.groups](https://docs.slack.dev/reference/events/message.groups/),
[groups:history](https://docs.slack.dev/reference/scopes/groups.history/),
[Socket Mode](https://docs.slack.dev/tools/python-slack-sdk/socket-mode/),
[conversations.create](https://docs.slack.dev/reference/methods/conversations.create/),
[conversations.invite](https://docs.slack.dev/reference/methods/conversations.invite/).

## 10. Независимый аудит границы Noosphere Lite MCP

Проверенный локальный базовый commit:
`b0f4b547c76182797ab7138423145e14a6ab77df`.
Ветка интеграции: `integration/opendot-provider-lab-20261218`.
Прочитан публичный portable core; это не аудит закрытого YodaBR deployment
и не подтверждение его фактических ACL.

### Наблюдения из исходников

1. [`mcp_server.py`](../noosphere_lite/mcp_server.py) запускает stdio MCP и
   регистрирует операции чтения и записи на одном `MemoryVault`. В этом
   адаптере нет аутентифицированного principal, per-agent ACL или профиля
   read-only tools. Доступ к stdio-процессу является доверенной границей.
2. [`vault.py`](../noosphere_lite/vault.py) предоставляет `read(id)` для
   любой неархивной записи, глобальный поиск и обход соседних узлов.
   Скрытие `memory_search` не защищает записи, если остаётся `memory_read`.
   Ограничения глубины и размера уменьшают объём ответа, но не определяют
   право доступа.
3. [`briefing.py`](../noosphere_lite/briefing.py) и
   [`evidence.py`](../noosphere_lite/evidence.py) прямо указывают, что
   `project:` и `scope` являются фильтрами, а не ACL. Клиент может выбрать
   другое значение. Trust/freshness/source-matched статусы также не являются
   разрешением раскрывать информацию.
4. [`context_r02.py`](../noosphere_lite/context_r02.py) в обычном режиме
   вызывает глобальный `vault.context`; параметр `scope` ограничивает
   только evidence lane. Даже strict evidence scope не является
   multi-tenant authorization.
5. Логическое чтение vault не обязательно является filesystem read-only:
   `read/search -> _snapshot -> _reconcile` может восстановить повреждённую
   или отставшую копию журнала. Этот механизм должен оставаться у
   доверенного владельца vault. Монтирование журналов read-only само по
   себе не превращает нынешний MCP в готовый безопасный read-only сервис.
6. `memory_status`, `memory_git_*`, peer tools и графовые ответы могут
   раскрыть дополнительные сведения. `NSL_GIT_ROOTS_JSON`, `NSL_PEER_DB`,
   `NSL_KEY_FILE`, provider keys и YodaBR credentials не должны наследоваться
   недоверенным процессом OpenDot.
7. Portable federation принимает разрешённые read-only источники, но
   возлагает access control на вызывающий код. Peer bridge относится к
   независимым внешним проектам Noosphere и не даёт готовой границы
   доступа к основной памяти владельца.

Дополнительные локальные основания:
[Encrypted briefings, limitations](encrypted-briefings-r02.md),
[Federated evidence](FEDERATED_EVIDENCE_R04.md),
[Peer interoperability](PEER_NOOSPHERE_INTEROP_R01.md).

### Минимальная безопасная интеграция без новой платформы

**Не подключать OpenDot напрямую к основному stdio MCP/vault и не
передавать ему YodaBR credential.** Для первого этапа достаточно
передавать существующему OpenDot runner только синтетическую задачу,
выбранную историю тестового thread и подготовленные общие synthetic notes.
Инструменты доступа к памяти или инфраструктуре в модель не выдаются.

Если нужен retrieval, добавить узкий режим в существующий доверенный
серверный адаптер Ноосферы. Он сохраняет vault/key у нынешнего владельца и
выдаёт только представление разрешённых synthetic записей:

- Principal и workspace определяются аутентификацией запроса, не полями
  модели. Project/test scope фиксируется сервером.
- Allowlist содержит явные record IDs и одобренные revisions/content
  digests. Одного `project:opendot-lab` недостаточно: изменившуюся запись
  следует повторно проверить перед раскрытием.
- Поиск, ранжирование, обход графа и счётчики выполняются по разрешённому
  набору. Нельзя сначала искать во всей базе и затем скрывать тела: titles,
  IDs, snippets, counts, links и сообщения об ошибках тоже раскрывают данные.
- Ответ содержит только нужные title/text/provenance поля, ограничен по
  размеру и не включает неизвестные source paths, ключи или соседние узлы.
- Нет произвольного `memory_read`, записи, экспорта, peer retrieval,
  Git anchors, shell/SSH, VM/infra tools или dispatch в рабочие репозитории.
- Предложения агента о новых знаниях остаются непроверенными материалами
  тестового run. Добавление их в общую память и изменение разрешённого
  набора выполняет доверенный действующий компонент после review.

Это тонкая граница доступа вокруг существующего ядра, а не новая база,
шифровальный формат, векторный индекс или параллельная Ноосфера. Если
действующий deployment уже имеет эквивалентный principal/ACL projection,
использовать его после проверки поведения. По одному публичному repo
наличие такого закрытого адаптера подтвердить нельзя.

Рекомендуемые приёмочные сценарии для будущего адаптера: неизвестный
principal; чужой scope; известный private record ID; private neighbor;
изменение одобренной записи после approval; скрытые counts; повтор события;
параллельное исчерпание turn/token budget; попытка получить secret или
вызвать неразрешённый tool. Этот документ фиксирует требования аудита;
указанные runtime-сценарии здесь не запускались.
