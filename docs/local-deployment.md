# Локальная онлайн-версия через Docker Compose

## 1. Допуск к игровому серверу

POST `/v1/game-access/ticket` принимает пользовательский access JWT в Authorization.
Ответ: `ticket`, `expires_at`, `server_url`, `player_id`; ответ не кешируется.
Билет Ed25519 действует 45 секунд, содержит UUID игрока и сессии, issuer/audience,
назначение `game_ticket` и режим MOBA. При каждом reconnect клиент получает новый.
Подписанный claim `username` передаёт имя аккаунта игровому серверу. Сервер
публикует известные имена участников в `player_names` по сторонам `WHITE`/`BLACK`
в снимках драфта и партии; клиент показывает никнейм соперника. Старые билеты
без имени остаются допустимыми, но не предоставляют никнейм.
Закрытый ключ находится только в бэкенде, игровой процесс проверяет открытым.
Обычный access JWT, refresh и тестовые alice-local/bob-local для WSS не подходят.

Исходный `ChessGameServerPy` не изменяется. Контейнер монтирует его в
`/game-source:ro`. Внешний launcher из CGPythonBackend вызывает существующую фабрику
`create_app(settings, verifier=...)`; все комнаты, драфты и outbox находятся в
отдельном volume. Python bytecode в исходниках отключён.

В существующем WSS DTO билет ограничен 256 символами, а подписанный JWT длиннее.
Поэтому внешний ASGI-адаптер проверяет JWT в первом Authenticate и передаёт
существующему verifier короткий одноразовый handle, связанный только с этим
соединением. Другие команды и игровые правила не переписываются.

Проверка билета локальная, без ожидания HTTP под серверным lock. Уже выданный билет
остаётся пригодным до истечения своих 45 секунд после выхода из аккаунта; немедленный
отзыв офлайн-билета не заявляется. Истёкшие и поддельные билеты отклоняются.

## 2. Kotlin-клиент

Песочница использует тот же выбранный HTTPS-адрес платформы и аккаунт. Клиент
запрашивает `POST /v1/game-access/sandbox/ticket` с access JWT; backend возвращает
короткоживущий Ed25519-билет с `mode=SANDBOX` и WSS-адрес `/ws/sandbox` на хосте
настроенного `GAME_SERVER_URL`. Клиент не подставляет localhost и не отправляет
локальный тестовый билет при настроенном аккаунте. При reconnect запрашивается
новый билет через обычное обновление сессии аккаунта.

Caddy направляет `/ws` и `/ws/sandbox` игровому серверу. Launcher отдельно
проверяет назначение билетов: MOBA не открывает sandbox, SANDBOX не открывает
матчмейкинг. Production sandbox включается явной передачей `sandbox_verifier`
в фабрику приложения; `local_mode=False` и запрет локальных билетов сохраняются.
Песочницы личные, живут в памяти и не создают результатов/статистики в Neon.

Для обновления уже работающего контура с Neon собрать общий образ, пересоздать
только приложения и перечитать конфигурацию прокси:

```powershell
docker compose --env-file .local/docker/compose.env build backend
docker compose --env-file .local/docker/compose.env up -d --no-deps backend game
docker compose --env-file .local/docker/compose.env restart proxy
```

Миграции БД для sandbox не нужны. Туннель и его текущий адрес сохраняются.
Клиент обновляется из того же коммита на Windows и macOS.

В существующий client-libgdx добавлены вход и регистрация, профиль, история и
статистика. «Играть» с backendUrl ведёт в сетевую очередь. Драфт и расстановка
показывают серверные каталог, доступные действия, составы и клетки; клиент не
вычисляет законность самостоятельно. Сессия сохраняется при переходе к партии.

HTTP работает асинхронно, изменения UI приходят в render thread. Параллельные 401
используют один refresh; потерянный ответ на уже начатую ротацию не приводит к
повторной отправке старого refresh. При включённом запоминании входа клиент Windows
сохраняет refresh в Диспетчере учётных данных текущего пользователя. При следующем
запуске он обменивает его на новую пару токенов. «Выйти» удаляет сохранённый вход.
Одновременно хранить сессию для одного адреса платформы может один запущенный
клиент. Второй клиент доступен для игры с ручным входом.

Состояния PENDING, BLOCKED, ошибки локального сохранения и BACKEND_CONFIRMED
показываются отдельно. История доступна по HTTPS от имени аккаунта. Локальные
матчи и песочница продолжают работать без backendUrl.

## 3. Состав и запуск Compose

Нужны Docker Desktop с Linux containers, Python 3.12 и JDK 21 для клиента.
Сначала установить зависимости бэкенда по README. База данных всегда внешняя.
До `init` сохраните её URL `postgresql+asyncpg://…` в
`.local/docker/secrets/database_url` с ограниченными правами доступа.
`init` не создаёт БД и не заменяет существующее подключение. Пример для текущих путей:

```powershell
.\.venv\Scripts\python.exe scripts/local_compose.py init --server-source 'C:/Users/Aleksandr/PycharmProjects/ChessGameServerPy' --java-home 'C:/Users/Aleksandr/.jdks/ms-21.0.13.0.2'
.\.venv\Scripts\python.exe scripts/local_compose.py --context desktop-linux up
.\scripts\start_client.ps1
```

Открыть второй терминал и ещё раз выполнить start_client.ps1 для второго игрока.
Для регистрации нужны разные имена. Имя 3..32 ASCII-символа [A-Za-z0-9_], пароль
12..128 символов. Подробный контракт — [auth.md](auth.md).

В Linux без специального Docker context убрать `--context desktop-linux`.
`DOCKER_HOST=tcp://localhost:2375` может мешать Docker Desktop; явный context
desktop-linux использует правильный локальный engine без включения TCP API.

| Сервис | Назначение |
| --- | --- |
| backend | HTTP API и отдельный TLS gRPC listener |
| game | Неизменённый сервер через внешний launcher и read-only bind mount |
| proxy | Caddy, HTTPS/WSS на https://localhost:8443 |
| monitor | Проверки готовности и счётчики доставки без вывода игровых фактов |

В Compose нет PostgreSQL и контейнера миграций. Backend подключается к внешней БД.
Стандартная команда его контейнера сначала выполняет `alembic upgrade head`,
а затем запускает HTTP/gRPC. При ошибке миграции сервер не запускается.
Игровой сервер, мониторинг и тестовый контейнер имеют собственные команды запуска
и не выполняют миграции при старте.
На хост опубликован только 127.0.0.1:8443; внутренние HTTP и gRPC не публикуются. gRPC защищён TLS с проверкой локальной CA;
внешний HTTPS/WSS проверяет тот же локальный корень доверия.

Длительность матча задаёт `MATCH_SECONDS` в `.local/docker/compose.env`.
По умолчанию каждому игроку даётся 1200 секунд (20 минут). После изменения
настройки пересоздайте контейнер `game`; новый лимит применяется к новым матчам.

Init создаёт `.local/docker/compose.env` без секретов, отдельные случайные секреты
и сертификаты в `.local/docker/secrets`, truststore для JVM в
`.local/docker/client-truststore.p12`. Эти файлы игнорируются Git и Docker build.
Повторный init не заменяет существующие ключи, URL внешней БД и сертификаты. Приватный
CA-ключ не монтируется в контейнеры. Compose передаёт секреты файлами /run/secrets,
а не значениями в Dockerfile или environment.

Это локальная CA: браузер не доверяет ей автоматически. Клиент запускается с
созданным truststore; системное доверие Windows и браузера скрипт не меняет.
Для ручных HTTPS-проверок использовать ca.crt, не отключать проверку сертификатов.

Состояние и мониторинг:

```powershell
.\.venv\Scripts\python.exe scripts/local_compose.py --context desktop-linux status
docker --context desktop-linux compose --env-file .local/docker/compose.env logs --tail 30 monitor
```

Monitor пишет JSON при смене состояния: готовность backend/game, количества
PENDING/SENDING/CONFIRMED/BLOCKED/CORRUPT. Ошибки и блокировки имеют level=ERROR.
Токены, пароли и полные результаты не выводятся. Логи отдельных сервисов доступны
той же командой logs backend/game/proxy. Docker healthchecks проверяют readiness.

Миграции выполняются автоматически внутри backend при его запуске. Для отдельного
ручного применения схемы без запуска HTTP/gRPC можно выполнить:

```bash
docker compose --env-file .local/docker/compose.env -f compose.yaml run --rm --no-deps backend python -m alembic upgrade head
```

Эта команда обращается к той же настроенной внешней БД. Резервные копии храните у внешнего
провайдера БД. Прежние команды локального `backup`/`verify-backup` удалены.

Остановка без удаления данных:

```powershell
.\.venv\Scripts\python.exe scripts/local_compose.py --context desktop-linux stop
```

Не использовать down -v для обычной остановки: это удаляет volumes. Здесь не
настраиваются VPS, публичный домен и внешние TLS-сертификаты — выбран локальный
Compose. Идентификатор BALANCE_VERSION обозначает текущий неизменяемый локальный
набор параметров; при изменении баланса его нужно менять явно.

## 4. Сквозные и автоматические проверки

Тесты бэкенда в Docker с настроенным внешним PostgreSQL:

```powershell
docker --context desktop-linux compose --env-file .local/docker/compose.env --profile test run --rm --no-deps tests
```

Тестовый контейнер монтирует source/tests/migrations и серверные исходники только
для чтения. Каждая SQL-проверка использует собственную случайную схему PostgreSQL;
рабочие таблицы и матчи не очищаются.

В клиентском проекте:

```powershell
.\gradlew.bat :client-libgdx:jvmTest
.\gradlew.bat :client-libgdx:fullAccountSmoke -PbackendUrl=https://localhost:8443 '-PtrustStore=C:/Users/Aleksandr/PycharmProjects/CGPythonBackend/.local/docker/client-truststore.p12'
.\gradlew.bat :client-libgdx:accountUiSmoke -PbackendUrl=https://localhost:8443
```

Full smoke создаёт два тестовых аккаунта, проверяет вход/профиль, получает свежие
билеты, выполняет 16 действий драфта, 10 размещений, ждёт старта партии,
переподключается, завершает сдачей и ждёт обе истории и статистику. Эти записи
остаются в локальной БД как обычные тестовые матчи. Account UI smoke проверяет
отрисовку формы и маскирование пароля в скрытом окне без отправки credentials.

Исходники сервера проверяются сравнением хешей до и после. Дополнительно inspect
контейнера должен показывать read-write=false для /game-source.
