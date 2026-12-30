"""Russian translations of the interface texts: the English text (the key passed to tr()) -> Russian.

Every tr() key in app/ must be here (tests/test_i18n.py checks it). Placeholders such as {name} stay as they are.
"""

RU: dict[str, str] = {
    "\n… ({n} more characters)":
        "\n… (ещё {n} символов)",
    " (API credits)":
        " (API-кредиты)",
    " (beyond the thresholds, by the “Run now” button)":
        " (сверх порогов, по кнопке «Запустить сейчас»)",
    " (the push failed: {error})":
        " (push не удался: {error})",
    " (the tasks' memory limit is {n} MB)":
        " (лимит памяти задач {n} МБ)",
    " Going on at about {time}.":
        " Продолжу примерно {time}.",
    " and pushed to origin":
        " и отправлена в origin",
    " in the files: {files}":
        " в файлах: {files}",
    " · tasks proposed: {n}":
        " · предложено задач: {n}",
    " · ⚠ processes killed for memory: {n}":
        " · ⚠ процессов убито из-за памяти: {n}",
    " — Fire URL not found":
        " — Fire URL не найден",
    " — going on when memory frees up":
        " — продолжу, когда освободится",
    " — paid extra usage is on!":
        " — идёт платная доплата!",
    " — the API trigger token is wrong or revoked":
        " — токен API-триггера неверный или отозван",
    " — the merge was aborted":
        " — слияние отменено",
    " — too many runs, try again later":
        " — слишком много запусков, попробуйте позже",
    "(the rest is in Nightshift)":
        "(дальше — в Nightshift)",
    "- \"description\": a string — briefly, what the project is;\n- \"services\": systemd services that must be running, one per line (for example \"myapp\");\n- \"health_url\": addresses to check, one per line; an answer of 2xx/3xx means all is well;\n- \"health_cmd\": a check command (exit code 0 means all is well) or an empty string;\n- \"links\": useful links, lines like \"Title | https://…\" (site, admin panel, repository, store);\n- \"server_notes\": markdown — where and how the project runs on the server: folders, user, ports, domains, how\n  a new version is rolled out, backups, what must not be touched without the owner;\n- \"deploy_cmd\": the command that rolls out a new version (the “Deploy” button runs it in the project folder\n  as the Nightshift user), or \"\"; only what this user can really run without sudo or a password;\n- \"artifacts_dir\": the project folder that opens first on the “Artifacts” tab (or \"\");\n- \"push_tags\": true/false — whether to push release tags to origin;\n- \"auto_commit\": true/false — whether to commit the result of every successful task.":
        "- \"description\": строка — коротко, что это за проект;\n- \"services\": службы systemd, которые должны работать, по одной в строке (например \"myapp\");\n- \"health_url\": адреса для проверки, по одному в строке; ответ 2xx/3xx — всё хорошо;\n- \"health_cmd\": команда проверки (код выхода 0 — всё хорошо) или пустая строка;\n- \"links\": полезные ссылки, строки вида \"Название | https://…\" (сайт, админка, репозиторий, магазин);\n- \"server_notes\": markdown — где и как проект работает на сервере: папки, пользователь, порты, домены, как\n  выкатывается новая версия, бэкапы, что нельзя трогать без владельца;\n- \"deploy_cmd\": команда, которой выкатывается новая версия (кнопка «Деплой» запускает её в папке проекта\n  от пользователя Nightshift), или \"\"; только то, что этот пользователь реально может выполнить без sudo и пароля;\n- \"artifacts_dir\": папка проекта, которая откроется первой во вкладке «Артефакты» (или \"\");\n- \"push_tags\": true/false — отправлять ли теги релизов в origin;\n- \"auto_commit\": true/false — коммитить ли результат каждой успешной задачи.",
    "5 hours":
        "5 часов",
    "5-hour window: {five}% (threshold {cap}%)":
        "5-часовое окно: {five}% (порог {cap}%)",
    ": tasks paused until the restart — {n}":
        ": задач на паузе до перезапуска — {n}",
    "; text: {path}":
        "; текст: {path}",
    "A git action (fetch, push or merge) is going on in the project: try again in a minute":
        "В проекте идёт действие git (fetch, push или слияние) — попробуйте через минуту",
    "A project with this folder already exists":
        "Проект с этой папкой уже есть",
    "A task can't depend on itself":
        "Задача не может зависеть от самой себя",
    "A task is running in the project: stop it first":
        "В проекте выполняется задача — сначала остановите её",
    "A task is working in the project now: wait for it to finish":
        "В проекте сейчас работает задача — дождитесь, пока она закончится",
    "A title or a task text is needed":
        "Нужен заголовок или текст задачи",
    "API credits mode is on, and Remote Control works only with the subscription":
        "Включён режим API-кредитов, а Remote Control работает только от подписки",
    "API credits mode is on: cloud sessions work only with the subscription":
        "Включён режим API-кредитов: облачные сессии работают только от подписки",
    "API credits: ${spent} of ${limit} spent":
        "API-кредиты: потрачено ${spent} из ${limit}",
    "API error":
        "Ошибка API",
    "Accept":
        "Принять",
    "Accept the task first":
        "Сначала примите задачу",
    "Accepted":
        "Принята",
    "Access only through the Nightshift address":
        "Доступ только через адрес Nightshift",
    "Add to it":
        "Дописать",
    "Added to the text of the task “{title}”.":
        "Дополнил текст задачи «{title}».",
    "An absolute path is needed (or set NIGHTSHIFT_PROJECTS_ROOT)":
        "Нужен абсолютный путь (или задайте NIGHTSHIFT_PROJECTS_ROOT)",
    "Artifact":
        "Артефакт",
    "At the end of the work, consider whether new tasks have come up that you did not do in this run: follow-up work, bugs you found, things the user asked to do later. If so, add this block as the very last thing in your answer\n```nightshift-tasks\n[{\"title\": \"short: what to do\", \"prompt\": \"in detail: what, why and where (files, context)\", \"kind\": \"claude\"}]\n```\nkind is \"claude\" if you can do the task yourself, or \"manual\" if a person is needed; for \"manual\" write a detailed step-by-step guide for the person in prompt: where to run it, the exact commands in full, what should come out and how to check it. No more than 5 tasks, only really new ones; if there are no new tasks, don't add the block. The owner decides whether to take them.":
        "В конце работы оцени, появились ли новые задачи, которые ты в этом запуске не сделал: продолжение работы, найденные баги, то, что пользователь попросил сделать потом. Если появились — последним в ответе добавь блок\n```nightshift-tasks\n[{\"title\": \"коротко: что сделать\", \"prompt\": \"подробно: что, зачем и где (файлы, контекст)\", \"kind\": \"claude\"}]\n```\nkind — \"claude\", если задачу можешь сделать ты сам, или \"manual\", если нужен человек; для \"manual\" в prompt напиши подробную пошаговую инструкцию для человека: где выполнять, точные команды целиком, что должно получиться и как проверить. Не больше 5 задач, только действительно новые; если новых задач нет, блок не добавляй. Владелец сам решит, брать ли их.",
    "Attachment not found: upload the file again":
        "Вложение не найдено — загрузите файл ещё раз",
    "Attachment: {names}":
        "Вложение: {names}",
    "Attachments: {names}":
        "Вложения: {names}",
    "Auto-commit failed: {error}":
        "Автокоммит не удался: {error}",
    "Automatic rollback: Nightshift {new} did not start after the deploy, so {old} is back. See journalctl -u nightshift, fix it and deploy again":
        "Автооткат: Nightshift {new} не запускался после деплоя — вернул {old}. Посмотрите journalctl -u nightshift и исправьте, потом выкатите снова",
    "Branch-off from task “{title}”":
        "Ответвление от задачи «{title}»",
    "CLI error":
        "ошибка CLI",
    "Can't tell which branch to merge into":
        "Не понял, в какую ветку вливать",
    "Cancel":
        "Отмена",
    "Cancel the input you started":
        "Отменить начатый ввод",
    "Cancelled":
        "Отменено",
    "Cancelled.":
        "Отменено.",
    "Changed your mind? /cancel":
        "Передумали — /cancel",
    "Chat from Claude: {url}":
        "Чат из Claude: {url}",
    "Check which tasks of the project “{name}” (folder {path}) are already done. The owner often does things by hand — on the server, in git, in the settings — and doesn't tick them off in the task list.\n\nTasks that are not marked done now:\n\n{tasks}\n\nFor each task look for evidence in the project and on the server: code and files, the git history (git log, git show), systemd services, cron, installed programs, configs. Only look: you may not change files, run, install or restart anything. If you can't access what you need, say so (unknown), don't guess. Set “done” only when there is concrete evidence that everything the task asks for is done.\n\nAt the end of your answer be sure to add a block with all the tasks from the list:\n```nightshift-done\n[{{\"id\": 12, \"verdict\": \"done\", \"evidence\": \"short: what you found and where (file, commit, service)\"}}]\n```\nverdict is \"done\" (done completely), \"partial\" (done in part: write what is missing), \"not_done\" (not done) or \"unknown\" (could not check: write why). Before the block, briefly list the outcome for the owner. Don't propose new tasks and don't ask questions.":
        "Проверь, какие задачи проекта «{name}» (папка {path}) уже выполнены. Владелец часто делает что-то руками — на сервере, в git, в настройках — и не отмечает это в списке задач.\n\nЗадачи, которые сейчас не отмечены выполненными:\n\n{tasks}\n\nДля каждой задачи найди свидетельства в проекте и на сервере: код и файлы, историю git (git log, git show), службы systemd, cron, установленные программы, конфиги. Только смотри: изменять файлы, запускать, устанавливать и перезапускать что-либо нельзя. Если доступа к нужному нет — так и скажи (unknown), не угадывай. «done» ставь, только когда есть конкретное свидетельство, что сделано всё, о чём просит задача.\n\nВ конце ответа обязательно добавь блок со всеми задачами из списка:\n```nightshift-done\n[{{\"id\": 12, \"verdict\": \"done\", \"evidence\": \"коротко: что нашёл и где (файл, коммит, служба)\"}}]\n```\nverdict — \"done\" (сделано полностью), \"partial\" (сделано частично: напиши, чего не хватает), \"not_done\" (не сделано) или \"unknown\" (не удалось проверить: напиши почему). Перед блоком коротко перечисли итог для владельца. Новые задачи не предлагай и вопросов не задавай.",
    "Check: which tasks are already done ({n})":
        "Проверка: что из задач уже сделано ({n})",
    "Checking the sign-in to Claude":
        "Проверяю вход в Claude",
    "Checking the subscription limits":
        "Проверяю лимиты подписки",
    "Claude cloud: {error}":
        "Облако Claude: {error}",
    "Claude did not return a JSON block with settings":
        "Claude не вернул блок JSON с настройками",
    "Claude did not return a nightshift-done block with the results of the check":
        "Claude не вернул блок nightshift-done с итогами проверки",
    "Claude is already checking the tasks of this project":
        "Claude уже проверяет задачи этого проекта",
    "Claude is already working on the settings of this project":
        "Claude уже разбирается с настройками этого проекта",
    "Claude is still answering: wait for the end of the answer or stop it":
        "Claude ещё отвечает — дождитесь конца ответа или остановите его",
    "Claude is waiting for your answer":
        "Claude ждёт вашего ответа",
    "Claude memory: {name}":
        "Память Claude: {name}",
    "Claude on the server can't sign in to the account":
        "Claude на сервере не может войти в аккаунт",
    "Claude on the server can't sign in to the account: a sign-in is needed (claude auth login)":
        "Claude на сервере не может войти в аккаунт — нужен вход (claude auth login)",
    "Claude proposed tasks: {n}, waiting for approval":
        "Claude предложил задач: {n} — ждут одобрения",
    "Cloud runs are not set up for this project: a scheduled task with an API trigger is needed (see Project settings → Claude cloud)":
        "Для этого проекта не настроен запуск в облаке: нужен сценарий (scheduled task) с API-триггером — см. Настройки проекта → Облако Claude",
    "Cloud session not found":
        "Облачная сессия не найдена",
    "Cloud session “{title}” is waiting to be sent":
        "Облачная сессия «{title}» ждёт отправки",
    "Cloud session “{title}” started in Claude":
        "Облачная сессия «{title}» запущена в Claude",
    "Cloud session: the message was not sent — {error}":
        "Облачная сессия: сообщение не отправлено — {error}",
    "Cloud sessions need a full sign-in to Claude on the server (claude auth login). The CLI answered: {answer}":
        "Облачным сессиям нужен полноценный вход в Claude на сервере (claude auth login). Ответ CLI: {answer}",
    "Connect the chat first":
        "Сначала подключите чат",
    "Context compacted":
        "Контекст сжат (compaction)",
    "Context compacted: from here on Claude sees a summary":
        "Контекст сжат — дальше Claude видит краткое содержание",
    "Continue":
        "Продолжить",
    "Copies to read: chats, documents, notes, designs and artifacts. The originals are in Claude, see the links.":
        "Копии для чтения: чаты, документы, заметки, дизайны и артефакты. Оригиналы — в Claude по ссылкам.",
    "Could not download “{name}” from Telegram ({reason}). The message was not sent: send it again.":
        "Не удалось скачать «{name}» из Telegram ({reason}). Сообщение не отправлено — пришлите его ещё раз.",
    "Could not mark the folder as trusted in ~/.claude.json":
        "Не удалось отметить папку как доверенную в ~/.claude.json",
    "Could not read the answer: {error}":
        "Не удалось разобрать ответ: {error}",
    "Could not send":
        "Не удалось отправить",
    "Could not send the message":
        "Не удалось отправить сообщение",
    "Could not start Claude Code ({path}): {error}":
        "Не удалось запустить Claude Code ({path}): {error}",
    "Could not start Claude Code: {error}":
        "Не удалось запустить Claude Code: {error}",
    "Could not start the cloud session":
        "Не удалось запустить облачную сессию",
    "Could not start the command: {error}":
        "Не удалось запустить команду: {error}",
    "Do the task whose full text is given in the input (stdin).":
        "Выполни задачу, полный текст которой передан во входных данных (stdin).",
    "Don't run":
        "Не запускать",
    "Done":
        "Выполнена",
    "Empty file":
        "Пустой файл",
    "Empty text":
        "Пустой текст",
    "Even pacing: up to {allowed}% of the week may be used by now, {week}% is used":
        "Равномерный расход: сейчас можно до {allowed}% недели, израсходовано {week}%",
    "Excel spreadsheet":
        "таблица Excel",
    "Executable not found: {path}":
        "Не найден исполняемый файл: {path}",
    "Failed":
        "С ошибкой",
    "File not found":
        "Файл не найден",
    "Files can't go to a cloud session: start a session on the server":
        "В облачную сессию файлы не передаются — начните сессию на сервере",
    "Folder not found":
        "Папка не найдена",
    "Folder not found: {path}":
        "Папка не найдена: {path}",
    "Follow-up for task “{title}”":
        "Уточнение для задачи «{title}»",
    "Git's own files are not shown":
        "Служебные файлы git не показываются",
    "Give the path to the project folder (or set NIGHTSHIFT_PROJECTS_ROOT)":
        "Укажите путь к папке проекта (или задайте NIGHTSHIFT_PROJECTS_ROOT)",
    "HEIC photo: Claude can't open it, a JPEG is needed":
        "фото HEIC — Claude его не откроет, нужен JPEG",
    "I don't know this command. The list: /help":
        "Не знаю такой команды. Список — /help",
    "I don't transcribe voice messages yet: a good speech recognition model wouldn't fit in the server's memory. Dictate the text with the microphone of your phone keyboard: it arrives as a normal message.":
        "Голосовые пока не расшифровываю: хорошей модели распознавания не хватит памяти сервера. Надиктуйте текст микрофоном на клавиатуре телефона — он придёт обычным сообщением.",
    "I forward errors, questions and answers of Claude from Nightshift and pass your messages to it.\n\n• Reply to any of my messages about a task: the text goes to the same session.\n• Write a normal message: I'll ask where to send it.\n• Photos and documents (up to 20 MB) go along with the caption, an album as one message.\n\n":
        "Я пересылаю ошибки, вопросы и ответы Claude из Nightshift и передаю ему ваши сообщения.\n\n• Ответьте (reply) на любое моё сообщение о задаче — текст уйдёт в ту же сессию.\n• Напишите обычное сообщение — я спрошу, куда его отправить.\n• Фото и документы (до 20 МБ) передам вместе с подписью, альбом — одним сообщением.\n\n",
    "I take video and audio only as a file: attach it via “File” (up to 20 MB). The message was not sent.":
        "Видео и аудио беру только файлом: прикрепите через «Файл» (до 20 МБ). Сообщение не отправлено.",
    "I understand text, photos and documents, but not this kind of message.":
        "Понимаю текст, фото и документы, а такое сообщение — нет.",
    "In progress":
        "В работе",
    "In the queue":
        "В очереди",
    "In the queue: {queued} · paused: {paused} · failed: {failed}":
        "В очереди: {queued} · на паузе: {paused} · с ошибкой: {failed}",
    "Internal Nightshift error: {error}":
        "Внутренняя ошибка Nightshift: {error}",
    "Internal error: {error}":
        "Внутренняя ошибка: {error}",
    "Interrupted by a service restart: check the session and send it again if needed":
        "Прервано перезапуском сервиса — проверьте сессию и отправьте ещё раз, если нужно",
    "Invalid branch":
        "Недопустимая ветка",
    "Invalid date format":
        "Неверный формат даты",
    "Invalid version name":
        "Недопустимое имя версии",
    "Last answer:":
        "Последний ответ:",
    "Limits: {parts} ({label})":
        "Лимиты: {parts} ({label})",
    "Mark as done":
        "Отметить выполненной",
    "Material from claude.ai for the project":
        "Материалы из claude.ai по проекту",
    "Material of this project from claude.ai (past chats, documents, notes, designs) is in {folder}, with a table of contents in README.md. These are read-only copies: look there when the task concerns them.":
        "Материалы этого проекта из claude.ai (прошлые чаты, документы, заметки, дизайны) лежат в {folder} — оглавление в README.md. Это копии только для чтения: загляни туда, когда задача их касается.",
    "Memory freed up: back in the queue":
        "Память освободилась — снова в очереди",
    "Memory of the project “{name}” in Claude":
        "Память проекта «{name}» в Claude",
    "Merge conflict":
        "Конфликт при слиянии",
    "Merge the branch {source} into {main}. The merge has a conflict{files}. Resolve the conflict keeping the meaning of both sides, run the tests and commit the merge into {main}. Don't push if the tests fail.":
        "Влей ветку {source} в {main}. При слиянии конфликт{files}. Разреши конфликт, сохранив смысл обеих сторон, прогони тесты и закоммить слияние в {main}. Не пушь, если тесты не проходят.",
    "Merge {branch} into {main} (conflict)":
        "Влить {branch} в {main} (конфликт)",
    "New session":
        "Новая сессия",
    "New session with Claude":
        "Новая сессия с Claude",
    "New task for the queue":
        "Новая задача в очередь",
    "New thread":
        "Новый тред",
    "Nightshift deploy{rev} passed the check: the service has worked {sec} s without failures":
        "Деплой Nightshift{rev} прошёл проверку: сервис работает {sec} с без сбоев",
    "Nightshift is connected to this chat.":
        "Nightshift подключён к этому чату.",
    "Nightshift is restarting (a deploy or the service stopping)":
        "Nightshift перезапускается (деплой или остановка службы)",
    "Nightshift needs JavaScript.":
        "Для работы Nightshift нужен JavaScript.",
    "Nightshift stopped while the deploy was running: check the log and run it again if needed":
        "Nightshift остановился, пока шёл деплой — проверьте лог и, если нужно, запустите снова",
    "Nightshift works again: going on":
        "Nightshift снова работает — продолжаю",
    "No connection to api.anthropic.com: {error}":
        "Нет связи с api.anthropic.com: {error}",
    "No data on the subscription limits: the CLI didn't report them, waiting (see the settings)":
        "Нет данных о лимитах подписки: CLI их не сообщил, жду (см. настройки)",
    "No data on the weekly limit: waiting for the limits check":
        "Нет данных о недельном лимите — жду проверку лимитов",
    "No deploy command: set it in the project settings":
        "Команда деплоя не задана — укажите её в настройках проекта",
    "No more than {n} files in one message":
        "Не больше {n} файлов в одном сообщении",
    "No more than {n} files in one message.":
        "Не больше {n} файлов в одном сообщении.",
    "No open tasks. A new one: /task, a new session: /new":
        "Открытых задач нет. Новая — /task, новая сессия — /new",
    "No sessions yet. To start one: /new":
        "Сессий пока нет. Начать — /new",
    "No unfinished tasks: nothing to check":
        "Нет невыполненных задач — проверять нечего",
    "Not found":
        "Не найдено",
    "Only a message with an error can be retried":
        "Повторить можно только сообщение с ошибкой",
    "Only the /new and /task commands work with files. The message was not sent.":
        "С файлами работают только команды /new и /task. Сообщение не отправлено.",
    "Opus week":
        "неделя Opus",
    "Other changes":
        "Другие изменения",
    "Outside the allowed hours ({hours})":
        "Вне разрешённых часов ({hours})",
    "Paid extra usage switched on":
        "Включилась платная доплата (extra usage)",
    "Paid extra usage switched on: stopping the task":
        "Включилась платная доплата (extra usage) — останавливаю задачу",
    "Paste the API trigger token":
        "Вставьте токен API-триггера",
    "Pause":
        "Пауза",
    "Pause the queue":
        "Поставить очередь на паузу",
    "Paused: Nightshift was restarting (a deploy); the task goes on by itself in the same session":
        "Пауза: Nightshift перезапускался (деплой) — задача продолжится сама в той же сессии",
    "Paused: the server ran short of memory":
        "Пауза: не хватало памяти на сервере",
    "Permission denied: {tool}":
        "Отказано в разрешении: {tool}",
    "Please sign in":
        "Нужно войти",
    "PowerPoint presentation":
        "презентация PowerPoint",
    "Project":
        "Проект",
    "Project folder not found: {path}":
        "Папка проекта не найдена: {path}",
    "Project not found":
        "Проект не найден",
    "Project not found.":
        "Проект не найден.",
    "Project “{name}” added":
        "Добавлен проект «{name}»",
    "Project “{name}” added (from a Claude Code session)":
        "Добавлен проект «{name}» (из сессии Claude Code)",
    "Project “{name}” removed from Nightshift (the files are untouched)":
        "Проект «{name}» удалён из Nightshift (файлы не тронуты)",
    "Project “{name}”: Claude found nothing to change in the settings":
        "Проект «{name}»: Claude не нашёл, что менять в настройках",
    "Project “{name}”: Claude is checking which tasks are already done ({n})":
        "Проект «{name}»: Claude проверяет, какие задачи уже сделаны ({n})",
    "Project “{name}”: Claude is looking at how to update the settings":
        "Проект «{name}»: Claude смотрит, как обновить настройки",
    "Project “{name}”: Claude proposes to change the settings ({keys})":
        "Проект «{name}»: Claude предлагает изменить настройки ({keys})",
    "Project “{name}”: a check failed ({failed})":
        "Проект «{name}»: проверка не прошла ({failed})",
    "Project “{name}”: cloud sessions are set up":
        "Проект «{name}»: настроен запуск облачных сессий",
    "Project “{name}”: git fetch failed — {error}":
        "Проект «{name}»: git fetch не удался — {error}",
    "Project “{name}”: settings changed from the command line":
        "Проект «{name}»: настройки изменены из командной строки",
    "Project “{name}”: the checks pass again":
        "Проект «{name}»: проверки снова проходят",
    "Project “{name}”: the settings Claude proposed are applied":
        "Проект «{name}»: применены настройки, предложенные Claude",
    "Proposed by Claude":
        "Предложил Claude",
    "Proposed from the command line":
        "Предложено из командной строки",
    "Question with options: {labels}":
        "Вопрос с вариантами: {labels}",
    "Queue and limits":
        "Очередь и лимиты",
    "Queue: {reason}":
        "Очередь: {reason}",
    "Recent sessions":
        "Последние сессии",
    "Recent sessions:":
        "Последние сессии:",
    "Refresh":
        "Обновить",
    "Reject":
        "Отклонить",
    "Rejected: “{title}”":
        "Отклонено: «{title}»",
    "Remote Control exited (code {code})":
        "Remote Control завершился (код {code})",
    "Remote Control needs a full sign-in to Claude on the server (claude auth login)":
        "Remote Control нужен полноценный вход в Claude на сервере (claude auth login)",
    "Remote Control “{name}” is off: {reason}":
        "Remote Control «{name}» выключен: {reason}",
    "Remote Control “{name}” is starting":
        "Remote Control «{name}» запускается",
    "Remote Control “{name}”: {reason}. Retrying in {min} min.":
        "Remote Control «{name}»: {reason}. Повтор через {min} мин.",
    "Reply":
        "Ответить",
    "Reply to this message or pick an option.":
        "Ответьте на это сообщение или выберите вариант.",
    "Reply to this message.":
        "Ответьте на это сообщение.",
    "Request refused (no X-Nightshift header)":
        "Запрос отклонён (нет заголовка X-Nightshift)",
    "Restart":
        "Перезапуск",
    "Restarting Nightshift ({reason})":
        "Перезапуск Nightshift ({reason})",
    "Resume the queue":
        "Снять очередь с паузы",
    "Retry after an error ({n}/{max})":
        "Повтор после ошибки ({n}/{max})",
    "Retrying the request: {error} (attempt {attempt}/{max}, in {sec} s)":
        "Повтор запроса: {error} (попытка {attempt}/{max}, через {sec} с)",
    "Run not found":
        "Запуск не найден",
    "Run now":
        "Запустить сейчас",
    "Send again":
        "Отправить ещё раз",
    "Sent: “{title}”. I'll send the answer here.":
        "Отправлено: «{title}». Ответ пришлю сюда.",
    "Session not found":
        "Сессия не найдена",
    "Session without text":
        "Сессия без текста",
    "Session {id} · model {model} · mode {mode}":
        "Сессия {id} · модель {model} · режим {mode}",
    "Sessions":
        "Сессии",
    "Settings from a description: {text}":
        "Настройки по описанию: {text}",
    "Sheet":
        "Лист",
    "Slide {n}":
        "Слайд {n}",
    "Sonnet week":
        "неделя Sonnet",
    "Starting…":
        "Запускаю…",
    "State":
        "Состояние",
    "Stop":
        "Остановить",
    "Stop the task first":
        "Сначала остановите задачу",
    "Stopped by hand":
        "Остановлено вручную",
    "Stopped: memory ran short":
        "Остановлено: не хватило памяти",
    "Stopped: {reason}":
        "Остановлено: {reason}",
    "Stopping “{title}”: {reason}":
        "Останавливаю «{title}»: {reason}",
    "Stopping…":
        "Останавливаю…",
    "Summary of the earlier part of the conversation":
        "Краткое содержание предыдущей части разговора",
    "Switched off in the project settings":
        "Выключен в настройках проекта",
    "Taken out of the queue":
        "Убрано из очереди",
    "Task":
        "Задача",
    "Task check: {summary}":
        "Проверка задач: {summary}",
    "Task for the queue":
        "Задача в очередь",
    "Task not found":
        "Задача не найдена",
    "Task “{title}” ended with an error":
        "Задача «{title}» завершилась с ошибкой",
    "Task “{title}” is done":
        "Задача «{title}» выполнена",
    "Task “{title}” is paused":
        "Задача «{title}» поставлена на паузу",
    "Task “{title}” is paused until Nightshift restarts":
        "Задача «{title}» на паузе до перезапуска Nightshift",
    "Task “{title}” is stopped":
        "Задача «{title}» остановлена",
    "Task “{title}” is waiting for your answer":
        "Задача «{title}» ждёт вашего ответа",
    "Task “{title}” not started: no folder {path}":
        "Задача «{title}» не запущена: нет папки {path}",
    "Task “{title}” resumed":
        "Продолжена задача «{title}»",
    "Task “{title}” started":
        "Запущена задача «{title}»",
    "Task “{title}” was interrupted":
        "Задача «{title}» прервана",
    "Task “{title}” was paused by a restart: going on":
        "Задача «{title}» была на паузе из-за перезапуска — продолжаю",
    "Task “{title}” won't stop at the weekly threshold":
        "Задача «{title}» не остановится на пороге недели",
    "Tasks":
        "Задачи",
    "Tasks running: {n}":
        "Выполняется задач: {n}",
    "Tasks running: {n} · the next one starts once it is clear how much memory the first one needs":
        "Выполняется задач: {n} · следующая стартует, когда станет видно, сколько памяти нужно первой",
    "Tasks running: {n} · the next one waits for memory ({memory})":
        "Выполняется задач: {n} · следующая ждёт памяти ({memory})",
    "Tasks running: {n} · the next one waits: memory ran short recently":
        "Выполняется задач: {n} · следующая ждёт: недавно не хватило памяти",
    "Tasks: running, waiting, failed":
        "Задачи: идут, ждут, с ошибкой",
    "Telegram connected: the bot forwards errors and questions, and sessions can be run through it":
        "Telegram подключён: бот пересылает ошибки и вопросы, через него можно управлять сессиями",
    "Telegram did not accept the token":
        "Telegram не принял токен",
    "Telegram did not answer: {error}":
        "Telegram не ответил: {error}",
    "Telegram disconnected":
        "Telegram отключён",
    "Telegram doesn't accept the token: get a new one from @BotFather":
        "Telegram не принимает токен — выпустите новый у @BotFather",
    "Telegram error":
        "ошибка Telegram",
    "Test: Nightshift is in touch.":
        "Проверка: Nightshift на связи.",
    "That didn't work":
        "Не получилось",
    "That didn't work: an internal Nightshift error, details are in the service log.":
        "Не получилось: внутренняя ошибка Nightshift, подробности в журнале службы.",
    "The CLI did not report the limits (a subscription and a recent Claude Code are needed)":
        "CLI не сообщил данные о лимитах (нужна подписка и свежая версия Claude Code)",
    "The Fire URL should look like https://api.anthropic.com/v1/claude_code/routines/trig_…/fire":
        "Fire URL должен выглядеть как https://api.anthropic.com/v1/claude_code/routines/trig_…/fire",
    "The branch is already merged or doesn't exist":
        "Ветка уже влита или её нет",
    "The chat is set in .env (NIGHTSHIFT_TELEGRAM_CHAT_ID): remove it there":
        "Чат задан в .env (NIGHTSHIFT_TELEGRAM_CHAT_ID) — уберите его там",
    "The command exited with code {code}":
        "Команда завершилась с кодом {code}",
    "The export has neither conversations.json nor projects":
        "В экспорте нет ни conversations.json, ни проектов",
    "The file is bigger than {n} MB":
        "Файл больше {n} МБ",
    "The folder is not marked as trusted for Claude Code":
        "Папка не отмечена как доверенная для Claude Code",
    "The limit renewed: back in the queue":
        "Лимит обновился — снова в очереди",
    "The limits check failed: {error}":
        "Проверка лимитов не удалась: {error}",
    "The local {main} has diverged from origin/{main}: sort it out first":
        "Локальная {main} разошлась с origin/{main} — сначала разберитесь с ней",
    "The message was not sent.":
        "Сообщение не отправлено.",
    "The owner gets your clarifying questions in Telegram and answers into this same session, so you may and should ask (even if it says above not to ask questions). Ask if: the task can be understood in different ways and the result clearly depends on the choice; a decision is hard or costly to undo (deleting data, migrations, a deploy, external services, money); data is missing that only the owner knows (access, preferences, texts); you can't move on without an action by hand from him. First do everything that doesn't depend on the answer, finish the work and add this block as the very last thing in your answer\n```nightshift-question\n{\"question\": \"a question that is clear without the rest of the text\", \"options\": [\"option 1\", \"option 2\"]}\n```\nIf there are obvious options, list them in options (you may leave it out). If you ask for an action by hand, put a step-by-step guide into question: where to run it, the exact commands, how to check the result. Don't ask about small things (names, wording, the order of steps): decide yourself and describe the choice in the report.":
        "Владелец получает твои уточняющие вопросы в Telegram и отвечает в эту же сессию, так что спрашивать можно и нужно (даже если выше сказано не задавать вопросов). Спроси, если: задачу можно понять по-разному и от выбора заметно зависит результат; решение трудно или дорого откатить (удаление данных, миграции, деплой, внешние сервисы, деньги); не хватает данных, которые знает только владелец (доступы, предпочтения, тексты); без его ручного действия дальше не продвинуться. Сначала сделай всё, что от ответа не зависит, закончи работу и последним в ответе добавь блок\n```nightshift-question\n{\"question\": \"вопрос, понятный без остального текста\", \"options\": [\"вариант 1\", \"вариант 2\"]}\n```\nЕсли есть очевидные варианты, перечисли их в options (можно не указывать). Если просишь ручное действие, положи в question пошаговую инструкцию: где выполнять, точные команды, как проверить результат. Мелочи (имена, оформление, порядок шагов) не спрашивай: решай сам и опиши выбор в отчёте.",
    "The owner has not answered your question and asks you to go on. Make a reasonable decision yourself, don't ask this question again and describe the choice in the report.":
        "Владелец не ответил на твой вопрос и просит продолжать. Прими разумное решение сам, не задавай этот вопрос снова и опиши выбор в отчёте.",
    "The path given is not a folder":
        "Указанный путь — не папка",
    "The path leads outside the project":
        "Путь выходит за пределы проекта",
    "The previous merge is not finished in {where}: finish or abort it (git merge --abort)":
        "В {where} не закончено прошлое слияние — его нужно завершить или отменить (git merge --abort)",
    "The process exited with code {code}":
        "Процесс завершился с кодом {code}",
    "The project has uncommitted changes: commit them first (or turn the check off in the project settings)":
        "В проекте есть незакоммиченные изменения — сначала закоммитьте их (или выключите проверку в настройках проекта)",
    "The project is not a git repository":
        "Проект не является git-репозиторием",
    "The project was deleted":
        "Проект удалён",
    "The queue is empty":
        "Очередь пуста",
    "The queue is paused":
        "Очередь на паузе",
    "The queue is paused: new tasks won't start, the running one will finish.":
        "Очередь на паузе: новые задачи не начнутся, идущая доработает.",
    "The queue is waiting now: {reason}.":
        "Сейчас очередь ждёт: {reason}.",
    "The queue is waiting: {reason}.":
        "Очередь ждёт: {reason}.",
    "The queue was paused":
        "Очередь поставлена на паузу",
    "The queue works again":
        "Очередь снова работает",
    "The queue works again.":
        "Очередь снова работает.",
    "The repository has no commits yet":
        "В репозитории ещё нет коммитов",
    "The service is stopping":
        "Сервис останавливается",
    "The service was restarted while it ran":
        "Сервис был перезапущен во время выполнения",
    "The session hasn't started yet: wait for the first answer":
        "Сессия ещё не началась — дождитесь первого ответа",
    "The session wasn't started from Nightshift":
        "Сессия не запущена из Nightshift",
    "The settings changed: restarting":
        "Настройки изменились — перезапускаю",
    "The sign-in to Claude on the server works again":
        "Вход в Claude на сервере снова работает",
    "The subscription limit is used up":
        "Лимит подписки исчерпан",
    "The task has had no runs yet: edit the task text":
        "У задачи ещё не было запусков — отредактируйте текст задачи",
    "The task has no session to continue yet":
        "У задачи ещё нет сессии, которую можно продолжить",
    "The task is already running":
        "Задача уже выполняется",
    "The task is just starting: try again in a few seconds":
        "Задача как раз запускается — повторите через несколько секунд",
    "The task is just stopping: press again in a minute":
        "Задача как раз останавливается — нажмите ещё раз через минуту",
    "The task is not in the queue":
        "Задача не в очереди",
    "The task is not running now":
        "Задача сейчас не выполняется",
    "The task it depends on was not found in this project":
        "Задача-зависимость не найдена в этом проекте",
    "The task no longer waits for approval":
        "Задача уже не ждёт одобрения",
    "The text of a running task can't be changed":
        "Нельзя менять текст выполняющейся задачи",
    "The title can't be empty":
        "Заголовок не может быть пустым",
    "The token is set in .env (NIGHTSHIFT_TELEGRAM_TOKEN): change it there":
        "Токен задан в .env (NIGHTSHIFT_TELEGRAM_TOKEN) — поменяйте его там",
    "The token looks incomplete: copy it whole from the “Token generated” window":
        "Токен выглядит неполным — скопируйте его целиком из окна «Token generated»",
    "The week reached {week}% (threshold {cap}%): paused until the reset":
        "Неделя достигла {week}% (порог {cap}%) — пауза до сброса",
    "The work on this task was interrupted (a usage limit or a service restart). Continue from where you stopped. If everything is already done, just give the final report.":
        "Работа над задачей была прервана (лимит использования или перезапуск сервиса). Продолжи с того места, где остановился. Если всё уже сделано, просто дай итоговый отчёт.",
    "The “{name}” limit is used up":
        "Лимит «{name}» исчерпан",
    "The “{name}” limit is used up at Anthropic: can't start before the reset":
        "Лимит «{name}» исчерпан у Anthropic — раньше сброса не запустить",
    "There are no projects yet: add the first one in the web interface.":
        "Проектов пока нет — добавьте первый в веб-интерфейсе.",
    "There are staged changes (git add) in {where}: commit them first":
        "В {where} есть изменения в индексе (git add) — сначала закоммитьте их",
    "There is no proposal":
        "Предложения нет",
    "This doesn't look like a bot token: @BotFather sends it as 123456789:ABC…":
        "Не похоже на токен бота: @BotFather присылает его в виде 123456789:ABC…",
    "This doesn't look like a claude.ai/code link or a cloud session ID (session_… / cse_…)":
        "Не похоже на ссылку claude.ai/code или ID облачной сессии (session_… / cse_…)",
    "This is a manual task":
        "Это ручная задача",
    "This is a manual task: it can't be sent to Claude":
        "Это ручная задача — её нельзя отправить в Claude",
    "This is a manual task: you do it, not Claude.":
        "Это ручная задача: её выполняете вы, а не Claude.",
    "This is a personal bot. To connect a chat, open Nightshift → Settings → Telegram and follow the link from there.":
        "Это личный бот. Чтобы подключить чат, откройте Nightshift → Настройки → Telegram и перейдите по ссылке оттуда.",
    "This is not a folder":
        "Это не папка",
    "This message has already been sent":
        "Это сообщение уже отправлено",
    "This message has already been sent or cancelled.":
        "Это сообщение уже отправлено или отменено.",
    "This project is already being deployed":
        "Деплой этого проекта уже идёт",
    "This question already has an answer, or the task has moved on.":
        "На этот вопрос уже есть ответ, или задача ушла дальше.",
    "This session's folder is not on the server: {path}":
        "Папки этой сессии нет на сервере: {path}",
    "This task no longer exists.":
        "Этой задачи больше нет.",
    "Thread named: {title}":
        "Тред назван: {title}",
    "Timed out":
        "Превышено время ожидания",
    "Timed out ({min} min): the command was stopped":
        "Превышено время ожидания ({min} мин) — команда остановлена",
    "To clone, the folder must be empty or not exist":
        "Для клонирования папка должна быть пустой или не существовать",
    "To the queue":
        "В очередь",
    "To the session “{title}”":
        "В сессию «{title}»",
    "Too many wrong attempts. Try again in {min} min.":
        "Слишком много неверных попыток. Попробуйте через {min} мин.",
    "Uncommitted edits in files the branch changes: {files}":
        "Незакоммиченные правки в файлах, которые меняет ветка: {files}",
    "Unexpected API answer: {answer}":
        "Неожиданный ответ API: {answer}",
    "Unknown setting: {key}":
        "Неизвестная настройка: {key}",
    "Unpause":
        "Снять с паузы",
    "Untitled chat":
        "Чат без названия",
    "Updating the limits data":
        "Обновляю данные о лимитах",
    "User":
        "Пользователь",
    "Version {version} released":
        "Выпущена версия {version}",
    "Wait for the current run to end":
        "Дождитесь окончания текущего запуска",
    "Waiting for a sign-in to Claude on the server":
        "Ждёт входа в Claude на сервере",
    "Waiting for an answer":
        "Ждут ответа",
    "Week":
        "Неделя",
    "Week: {week}% (threshold {cap}%): Remote Control is off until the reset":
        "Неделя: {week}% (порог {cap}%) — Remote Control выключен до сброса",
    "Week: {week}% — the queue threshold is {cap}% (with a {reserve}% reserve)":
        "Неделя: {week}% — порог очереди {cap}% (с запасом {reserve}%)",
    "What the bot can do":
        "Что умеет бот",
    "What was done":
        "Что сделано",
    "Where should this message go?":
        "Куда отправить это сообщение?",
    "Which project should the session start in?":
        "В каком проекте начать сессию?",
    "Which project should the task go to?":
        "В какой проект добавить задачу?",
    "Word document":
        "документ Word",
    "Write":
        "Написать",
    "Write a message for this session.":
        "Напишите сообщение для этой сессии.",
    "Write a message for “{title}”.":
        "Напишите сообщение для «{title}».",
    "Write the first message for Claude.":
        "Напишите первое сообщение для Claude.",
    "Write what to do.":
        "Напишите, что сделать.",
    "Wrong password":
        "Неверный пароль",
    "You are doing a task from a queue; nobody is watching and nobody will answer along the way. Make small decisions yourself and state them clearly in the final report. Work only inside the project folder. If something has to be done by a person (root rights, packages, access, settings of external services, a check by hand), write a detailed step-by-step guide for them: where to do it, the exact commands in full, what should come out and how to check it. At the end of your answer give a short report: what was done, which files were created or changed, what is left or needs checking.":
        "Ты выполняешь задачу из очереди; человек не следит за работой и по ходу не ответит. Мелкие решения принимай сам и явно описывай их в итоговом отчёте. Работай только внутри папки проекта. Если что-то должен сделать человек (права root, пакеты, доступы, настройки внешних сервисов, проверка руками), напиши для него подробную пошаговую инструкцию: где это делать, точные команды целиком, что должно получиться и как это проверить. В конце ответа дай короткий отчёт на русском: что сделано, какие файлы созданы или изменены, что осталось или требует проверки.",
    "You are setting up Nightshift, a dashboard that watches the project “{name}” (folder {path}) on this server.\n\nThe owner wrote what is needed:\n“{description}”\n\nCurrent settings (JSON):\n```json\n{settings}\n```\n\nFirst look at how everything really works, changing nothing: the project's README and docs, git remotes and branches, systemd services (systemctl status/show/list-units/cat), open ports (ss -ltnp), deploy files. You may not change files, run or restart anything.\n\nAnswer with one ```json block containing only the fields that need to change (leave the others out):\n{fields}\n\nAfter the JSON block, write in a sentence or two what you change and why. If there is nothing to change, return an empty object {{}}. The owner will see the changes and decide whether to apply them.":
        "Ты настраиваешь Nightshift — панель, которая следит за проектом «{name}» (папка {path}) на этом сервере.\n\nВладелец написал, что нужно:\n«{description}»\n\nТекущие настройки (JSON):\n```json\n{settings}\n```\n\nСначала посмотри, как всё устроено на самом деле, ничего не меняя: README и документацию проекта, git remote и ветки, службы systemd (systemctl status/show/list-units/cat), открытые порты (ss -ltnp), файлы деплоя. Изменять файлы, запускать и перезапускать что-либо нельзя.\n\nОтветь одним блоком ```json только с теми полями, которые нужно поменять (остальные не включай):\n{fields}\n\nПосле блока JSON одной-двумя фразами напиши, что и почему меняешь. Если менять нечего, верни пустой объект {{}}. Владелец увидит изменения и сам решит, применять ли их.",
    "You can go on with the “Continue” button when there is more memory (or ask Claude to do the same more frugally)":
        "Продолжить можно кнопкой «Продолжить», когда памяти будет больше (или попросите Claude делать то же экономнее)",
    "[Attachments: files on the server, open them with the Read tool]":
        "[Вложения: файлы на сервере — открой их инструментом Read]",
    "[artifact: {title}, see artifacts/]":
        "[артефакт: {title} — см. artifacts/]",
    "[image]":
        "[изображение]",
    "a merge (git merge) is not finished in the project folder: the interrupted task finishes it first":
        "в папке проекта не закончено слияние (git merge) — сначала его закончит прерванная задача",
    "a notification was not delivered: {error}":
        "уведомление не доставлено: {error}",
    "a task is already running in this project":
        "в этом проекте уже идёт задача",
    "another program already receives this bot's messages: Nightshift needs a bot of its own":
        "сообщения этого бота уже получает другая программа — для Nightshift нужен отдельный бот",
    "app":
        "приложение",
    "artifact":
        "артефакт",
    "auto-commit skipped: a merge is not finished in the folder, conflict in {files}":
        "автокоммит пропущен: в папке не закончено слияние, конфликт в {files}",
    "before starting a task":
        "перед запуском задачи",
    "before work outside the queue":
        "перед работой вне очереди",
    "by hand":
        "вручную",
    "chat":
        "чат",
    "deploy_cmd: the command is too long":
        "deploy_cmd: слишком длинная команда",
    "deploy_timeout_min: from 1 to 600 minutes":
        "deploy_timeout_min: от 1 до 600 минут",
    "design":
        "дизайн",
    "document":
        "документ",
    "done":
        "сделано",
    "done in part":
        "сделано частично",
    "during a long task":
        "во время долгой задачи",
    "effort: unknown value":
        "effort: неизвестное значение",
    "exit code {code}":
        "код {code}",
    "extra usage":
        "доплата",
    "file":
        "файл",
    "for Claude":
        "для Claude",
    "for Remote Control":
        "для Remote Control",
    "{error}. The repository asks for a login over HTTPS: it is private or the address is wrong. Use its SSH address and add this server's SSH key to the repository (Deploy keys)":
        "{error}. Репозиторий просит логин по HTTPS: он приватный или адрес неверный. Укажите его SSH-адрес и добавьте SSH-ключ этого сервера в репозиторий (Deploy keys)",
    "{error}. This server's SSH keys have no access to the repository (tried: {tried}). Add a key to its Deploy keys; GitHub gives one key to one repository only, so a new repository needs its own key and a Host alias for it in ~/.ssh/config, then the address {alias}:{path}":
        "{error}. У SSH-ключей этого сервера нет доступа к репозиторию (пробовали: {tried}). Добавьте ключ в его Deploy keys; GitHub даёт один ключ только одному репозиторию, поэтому новому репозиторию нужен свой ключ и Host-алиас для него в ~/.ssh/config, а адрес тогда {alias}:{path}",
    "git clone: timed out":
        "git clone: превышено время ожидания",
    "git fetch: exit code {code}":
        "git fetch: код {code}",
    "git is not installed":
        "git не установлен",
    "git: timed out":
        "git: превышено время ожидания",
    "in the queue":
        "стоит в очереди",
    "limit used up":
        "лимит исчерпан",
    "links: no more than 30 links":
        "links: не больше 30 ссылок",
    "links: “{line}” — a line like “Title | https://…” or just an address is needed":
        "links: «{line}» — нужна строка «Название | https://…» или просто адрес",
    "no access to the repository: add the server's deploy key in the repository settings":
        "нет доступа к репозиторию: добавьте deploy key сервера в настройках репозитория",
    "no connection to Telegram ({kind})":
        "нет связи с Telegram ({kind})",
    "no delegated cgroup (systemd Delegate=yes): no memory limit for tasks":
        "нет делегированной cgroup (systemd Delegate=yes) — лимит памяти для задач не задан",
    "no matching tasks in the answer":
        "подходящих задач в ответе нет",
    "no messages":
        "без сообщений",
    "no percentages":
        "без процентов",
    "not before {time}":
        "не раньше {time}",
    "not done":
        "не сделано",
    "notes":
        "заметки",
    "ok":
        "ок",
    "permission_mode: unknown mode":
        "permission_mode: неизвестный режим",
    "photo":
        "фото",
    "project file":
        "файл проекта",
    "project folder":
        "папка проекта",
    "project instructions":
        "инструкции проекта",
    "proposed by Claude, not accepted yet":
        "предложил Claude, ещё не принята",
    "rc_capacity: from 1 to 32":
        "rc_capacity: от 1 до 32",
    "rc_permission_mode: unknown mode":
        "rc_permission_mode: неизвестный режим",
    "rc_spawn: allowed are same-dir, worktree or session":
        "rc_spawn: допустимо same-dir, worktree или session",
    "service not found":
        "служба не найдена",
    "services: no more than 20 services":
        "services: не больше 20 служб",
    "services: “{name}” doesn't look like a systemd service name":
        "services: «{name}» — не похоже на имя службы systemd",
    "sign-in check":
        "проверка входа",
    "since {time}":
        "с {time}",
    "systemctl did not answer in time":
        "systemctl не ответил вовремя",
    "systemctl error":
        "ошибка systemctl",
    "systemctl not found: service checks work on Linux with systemd":
        "systemctl не найден: проверка служб работает на Linux с systemd",
    "tasks run in a cgroup of their own: together no more than {limit} MB (the service limit is {ceiling} MB); when memory runs out, the kernel stops the heaviest process of a task":
        "задачи работают в отдельной cgroup: вместе не больше {limit} МБ (лимит службы {ceiling} МБ); при нехватке ядро завершает самый тяжёлый процесс задачи",
    "terminal":
        "терминал",
    "text":
        "текст",
    "the bot is disconnected":
        "бот отключён",
    "the file is too big to get the text out of it":
        "файл слишком большой, чтобы достать из него текст",
    "the last run failed":
        "прошлый запуск с ошибкой",
    "the project folder is not a git repository":
        "папка проекта — не git-репозиторий",
    "the project is being deployed":
        "идёт деплой проекта",
    "the repository has no remote “origin”":
        "у репозитория нет remote «origin»",
    "the task is short of the service's memory ({memory}), the server began to hang. ":
        "задаче не хватает памяти службы ({memory}), сервер начал зависать. ",
    "the task is short of the tasks' memory limit ({memory}), it has hardly moved for a few minutes. ":
        "задаче не хватает лимита памяти для задач ({memory}), она почти не продвигалась несколько минут. ",
    "timed out":
        "превышено время ожидания",
    "timezone: unknown time zone":
        "timezone: неизвестный часовой пояс",
    "tool":
        "инструмент",
    "unclear":
        "не понять",
    "untitled":
        "без названия",
    "updates the task plan":
        "обновляет план задач",
    "waits for task #{id} “{title}”":
        "ждёт задачу #{id} «{title}»",
    "warning":
        "предупреждение",
    "week":
        "неделя",
    "week with extra usage":
        "неделя с доплатой",
    "while Remote Control is working":
        "во время работы Remote Control",
    "{key}: a list is expected":
        "{key}: ожидается список",
    "{key}: a number is needed":
        "{key}: нужно число",
    "{key}: a whole number is needed":
        "{key}: нужно целое число",
    "{key}: allowed values are {values}":
        "{key}: допустимые значения {values}",
    "{key}: can't read “{part}”, the format is 22:00-08:00":
        "{key}: не понимаю «{part}», нужен формат 22:00-08:00",
    "{key}: invalid time in “{part}”":
        "{key}: неверное время в «{part}»",
    "{key}: invalid value":
        "{key}: неверное значение",
    "{key}: the value is out of range":
        "{key}: значение вне диапазона",
    "{key}: the value is too long":
        "{key}: слишком длинное значение",
    "{key}: the value must be from {lo} to {hi}":
        "{key}: значение должно быть от {lo} до {hi}",
    "{key}: unknown type":
        "{key}: неизвестный тип",
    "{kind} in Claude: {link}\n\nCreated {created}, changed {updated}. The Claude export doesn't include the contents of artifacts, only the link.\n":
        "{kind} в Claude: {link}\n\nСоздан {created}, изменён {updated}. Экспорт Claude не включает содержимое артефактов, только ссылку.\n",
    "{name}: a status check failed ({failed})":
        "{name}: проверка статуса не прошла ({failed})",
    "{name}: deploy failed — {error}":
        "{name}: деплой не удался — {error}",
    "{name}: deploy succeeded":
        "{name}: деплой прошёл",
    "{name}: project instructions":
        "{name}: инструкции проекта",
    "{name}: project memory":
        "{name}: память проекта",
    "{name}: project timeline":
        "{name}: лента проекта",
    "{name}: session {date} — {label}":
        "{name}: сессия {date} — {label}",
    "{name}: thread “{head}”":
        "{name}: тред «{head}»",
    "{name}: version {version} released":
        "{name}: выпущена версия {version}",
    "{n} KB":
        "{n} КБ",
    "{n} MB":
        "{n} МБ",
    "{project}: task #{id} is in the queue. I'll send the result here.":
        "{project}: задача #{id} в очереди. Результат пришлю сюда.",
    "{project}: the session is created. I'll send the answer here.":
        "{project}: сессия создана. Ответ пришлю сюда.",
    "{project}: “{title}” is done":
        "{project}: «{title}» выполнена",
    "{project}: “{title}” is paused — {reason}. Going on at ~{time}":
        "{project}: «{title}» на паузе — {reason}. Продолжу ~{time}",
    "{project}: “{title}” is stopped — {reason}":
        "{project}: «{title}» остановлена — {reason}",
    "{project}: “{title}” not started — no folder {path}":
        "{project}: «{title}» не запущена — нет папки {path}",
    "{project}: “{title}” — error: {error}":
        "{project}: «{title}» — ошибка: {error}",
    "{project}: “{title}” — internal Nightshift error: {error}":
        "{project}: «{title}» — внутренняя ошибка Nightshift: {error}",
    "{project}: “{title}” — your answer is needed":
        "{project}: «{title}» — нужен ваш ответ",
    "{project}: “{title}” — {min} min":
        "{project}: «{title}» — {min} мин",
    "{reason}. The CLI answered: {answer}":
        "{reason}. Ответ CLI: {answer}",
    "{used} of {limit} MB used":
        "занято {used} из {limit} МБ",
    "— result —":
        "— результат —",
    "“{name}” is bigger than 20 MB: Telegram doesn't give bots such files. Attach it in the web interface. The message was not sent.":
        "«{name}» больше 20 МБ — такие файлы Telegram ботам не отдаёт. Прикрепите его в веб-интерфейсе. Сообщение не отправлено.",
    "“{name}”: Claude was asked to merge {branch} into {main}, resolving the conflict":
        "«{name}»: Claude поручено влить {branch} в {main} с разрешением конфликта",
    "“{name}”: deploy failed — {error}":
        "«{name}»: деплой не удался — {error}",
    "“{name}”: deploy started":
        "«{name}»: деплой начат",
    "“{name}”: deploy succeeded":
        "«{name}»: деплой прошёл",
    "“{name}”: the branch {branch} was pushed to origin":
        "«{name}»: ветка {branch} отправлена в origin",
    "“{name}”: {branch} merged into {main}":
        "«{name}»: {branch} влита в {main}",
    "“{name}”: {error}. The message was not sent.":
        "«{name}»: {error}. Сообщение не отправлено.",
    "“{title}” is running now: write when it finishes.":
        "«{title}» сейчас выполняется: напишите, когда она закончит.",
    "“{title}” is still running: wait for the answer or stop it (ℹ️ /tasks).":
        "«{title}» ещё выполняется: дождитесь ответа или остановите её (ℹ️ /tasks).",
    "“{title}”: the kernel stopped processes because memory ran short: {n}{limit}. The server and Nightshift went on working.":
        "«{title}»: ядро завершило процессов из-за нехватки памяти — {n}{limit}. Сервер и Nightshift при этом работали дальше.",
    "… (+{n} chars)":
        "… (+{n} симв.)",
    "… more rows are not shown (over {n})":
        "… дальше строки не показаны (больше {n})",
    "⏸ paused":
        "⏸ пауза",
    "▶️ running":
        "▶️ выполняется",
    "☐ not done":
        "☐ не выполнена",
    "✅ done":
        "✅ выполнена",
    "✦ proposed by Claude":
        "✦ предложил Claude",
    "❌ failed":
        "❌ ошибка",
    "🕒 in the queue":
        "🕒 в очереди",
    "a removed device":
        "удалённое устройство",
    "Give the device a name (up to 60 characters)":
        "Дайте устройству имя (до 60 символов)",
    "Device “{name}” added":
        "Устройство «{name}» добавлено",
    "Device “{name}”: a new token; the old one no longer works":
        "Устройство «{name}»: новый токен, старый больше не работает",
    "Device “{name}” removed":
        "Устройство «{name}» удалено",
    "Project “{name}”: the environment for devices was changed":
        "Проект «{name}»: изменено окружение для устройств",
    "Device not found":
        "Устройство не найдено",
    "A task is running on the device: stop it first":
        "На устройстве выполняется задача: сначала остановите её",
    "The device was removed: choose where to run the task":
        "Устройство удалено: выберите, где выполнять задачу",
    "The text has a zero byte":
        "В тексте есть нулевой байт",
    "Unknown device token: add the device again in Nightshift (Settings → Devices)":
        "Неизвестный токен устройства: добавьте устройство заново в Nightshift (Настройки → Устройства)",
    "Too big":
        "Слишком большой файл",
    "The session doesn't belong to this run":
        "Сессия не относится к этому запуску",
    "The task is running: where it runs can be changed after it stops":
        "Задача выполняется: где её выполнять, можно поменять после остановки",
    "Could not store the session: {error}":
        "Не удалось сохранить сессию: {error}",
    "The folder on devices must be a plain folder name (letters, digits, . _ -)":
        "Папка на устройствах — это просто имя папки (буквы, цифры, . _ -)",
    "device_git_url: a git address without spaces is needed":
        "device_git_url: нужен git-адрес без пробелов",
    "env_file: a file name inside the project is needed, like .env or config/.env":
        "env_file: нужно имя файла внутри проекта, например .env или config/.env",
    "Task “{title}” not started: {reason}":
        "Задача «{title}» не запущена: {reason}",
    " on the device “{name}”":
        " на устройстве «{name}»",
    "the device was removed: choose where to run the task":
        "устройство удалено: выберите, где выполнять задачу",
    "waits for the device “{name}” to come online":
        "ждёт, когда устройство «{name}» будет в сети",
    "the device “{name}” is busy with another task":
        "устройство «{name}» занято другой задачей",
    "{project}: “{title}” not started — {reason}":
        "{project}: «{title}» не запущена — {reason}",
    "no folder {path}":
        "нет папки {path}",
    "The device chosen for the task was removed: choose where to run it":
        "Устройство, выбранное для задачи, удалено: выберите, где её выполнять",
    "the device was removed":
        "устройство удалено",
    "the device stopped answering":
        "устройство перестало отвечать",
    "The device “{name}” went offline: {reason}":
        "Устройство «{name}» пропало из сети: {reason}",
    "the agent on the device was restarted":
        "агент на устройстве перезапустился",
    "The device “{name}” could not prepare the project: {error}":
        "Устройство «{name}» не смогло подготовить проект: {error}",
    "The device “{name}” went offline: the task goes on when it is back":
        "Устройство «{name}» пропало из сети: задача продолжится, когда оно вернётся",
    "{project}: “{title}” — the device “{name}” went offline; the task goes on when it is back":
        "{project}: «{title}» — устройство «{name}» пропало из сети; задача продолжится, когда оно вернётся",
    "Claude on the device “{name}” can't sign in to the account: run claude auth login there":
        "Claude на устройстве «{name}» не может войти в аккаунт: выполните там claude auth login",
    "{project}: “{title}” — {error}":
        "{project}: «{title}» — {error}",
    "Push after the task failed: {error}":
        "Push после задачи не удался: {error}",
    "The device could not prepare the project: {error}":
        "Устройство не смогло подготовить проект: {error}",
    "A GitHub repository address is needed, for example git@github.com:user/repo.git":
        "Нужен адрес репозитория на GitHub, например git@github.com:user/repo.git",
    "{alias} in ~/.ssh/config points at another host":
        "{alias} в ~/.ssh/config указывает на другой хост",
    "ssh-keygen is not installed":
        "ssh-keygen не установлен",
    "ssh-keygen: timed out":
        "ssh-keygen: превышено время ожидания",
    "Can't read the public key {path}":
        "Не удалось прочитать публичный ключ {path}",
    "Can't write to ~/.ssh: {error}":
        "Не удалось записать в ~/.ssh: {error}",
    "Deploy key {alias} created for {repo}":
        "Создан ключ доступа {alias} для {repo}",
    "The file is bigger than {size} MB: open it on the device": "Файл больше {size} МБ: откройте его на устройстве",
    "The device was removed": "Устройство удалено",
    "The project's files are on the device “{name}”, and it is offline now": "Файлы проекта на устройстве «{name}», а оно сейчас не в сети",
    "The device “{name}” did not answer in time": "Устройство «{name}» не ответило вовремя",
    "(its agent is older than the server: it updates itself between tasks)": "(его агент старше сервера: он обновится сам между задачами)",
    "The project is not on this device yet (no folder {folder})": "Проекта на этом устройстве ещё нет (нет папки {folder})",
    "Bad answer": "Неверный ответ",
    "The project has no device": "У проекта нет устройства",
    "The owner asks a question about this conversation. Only answer it: don't go on with the work and don't change anything (files, git, services): you can only read. If the conversation alone doesn't answer it, look at the files and the git history. If you can't find out, say so; don't guess.": "Владелец задаёт вопрос об этом разговоре. Только ответь на него: не продолжай работу и ничего не меняй (файлы, git, службы) — можно только читать. Если в самом разговоре ответа нет, посмотри файлы и историю git. Если выяснить не получается, так и скажи, не гадай.",
    "The owner asks a question about the project “{name}” (folder {path}). Only answer it: you can read the code and the files, look at the git history (git log, git show, git diff), but not change anything, run, install or restart. Answer from what you find and say where you found it (file, commit, task, session). If you can't find out, say so; don't guess.": "Владелец задаёт вопрос о проекте «{name}» (папка {path}). Только ответь на него: можно читать код и файлы, смотреть историю git (git log, git show, git diff), но нельзя ничего менять, запускать, устанавливать или перезапускать. Отвечай по найденному и говори, где это нашёл (файл, коммит, задача, сессия). Если выяснить не получается, так и скажи, не гадай.",
    "The project's Claude Code sessions, the newest first (id [last activity, messages] title):": "Сессии Claude Code этого проекта, сначала новые (id [последняя активность, сообщений] название):",
    "The project's tasks in Nightshift, the newest first (#id [status, date] title):": "Задачи проекта в Nightshift, сначала новые (#id [статус, дата] название):",
    "(none)": "(нет)",
    "their transcripts are the JSONL files <id>.jsonl in {folders}; they are big, so search them with Grep instead of reading them whole.": "их расшифровки — JSONL-файлы <id>.jsonl в {folders}; они большие, поэтому ищи в них через Grep, а не читай целиком.",
    "session": "сессия",
    "last message: {text}": "последнее сообщение: {text}",
    "A question about the project is answered on the server or a device, not in the cloud": "На вопрос о проекте Claude отвечает на сервере или устройстве, не в облаке",
    "Question": "Вопрос",
    "{project}: Claude looks into the project and answers here.": "{project}: Claude изучает проект и ответит сюда.",
    "A question about a project: Claude only reads and answers": "Вопрос о проекте: Claude только читает и отвечает",
    "Which project is the question about?": "О каком проекте вопрос?",
    "Ask about it": "Спросить о ней",
    "Write your question about this session: Claude answers in a branch-off and changes nothing.": "Напишите вопрос об этой сессии: Claude ответит в ответвлении и ничего не изменит.",
    "Write your question: Claude reads the project, its tasks and sessions and changes nothing.": "Напишите вопрос: Claude прочитает проект, его задачи и сессии и ничего не изменит.",
    'No key given': 'Клавиша не указана',
    'Unknown modifier “{name}” in “{combo}” (use ctrl, shift, alt, cmd)': 'Неизвестный модификатор «{name}» в «{combo}» (бывают ctrl, shift, alt, cmd)',
    'Unknown key “{key}” (named keys: {keys})': 'Неизвестная клавиша «{key}» (названия клавиш: {keys})',
    '{tool} is not installed': '{tool} не установлен',
    '{tool} did not finish in {seconds} s': '{tool} не завершился за {seconds} с',
    '{what} failed: {detail}': '{what}: ошибка — {detail}',
    'No screen support on this system': 'На этой системе нет поддержки экрана',
    'Missing: {tools}': 'Не хватает: {tools}',
    'macOS refused to control the mouse and keyboard: allow it in System Settings → Privacy & Security → Accessibility for {python} ({detail})': 'macOS не дала управлять мышью и клавиатурой: разрешите это в «Системные настройки → Конфиденциальность и безопасность → Универсальный доступ» для {python} ({detail})',
    'screencapture made no picture: allow Screen Recording in System Settings → Privacy & Security for {python}': 'screencapture не сделал снимок: разрешите «Запись экрана» в «Системные настройки → Конфиденциальность и безопасность» для {python}',
    'No key code for “{key}”: type it as text instead': 'Нет кода клавиши для «{key}»: введите это как текст',
    'no screenshot tool (install ImageMagick: sudo apt install imagemagick)': 'нет программы для снимков экрана (установите ImageMagick: sudo apt install imagemagick)',
    'no xdotool for the mouse and keys (sudo apt install xdotool)': 'нет xdotool для мыши и клавиш (sudo apt install xdotool)',
    'A Wayland session: xdotool reaches only X11 windows; choose an Xorg session at login': 'Сеанс Wayland: xdotool достаёт только до окон X11; выберите сеанс Xorg при входе',
    'Could not take a screenshot: {errors}': 'Не удалось сделать снимок экрана: {errors}',
    'PowerShell is not found': 'PowerShell не найден',
    'Unknown action “{action}”': 'Неизвестное действие «{action}»',
    'The action “{action}” needs a point on the screen': 'Действию «{action}» нужна точка на экране',
    'The text is longer than {n} characters': 'Текст длиннее {n} символов',
    'Unknown button “{button}”': 'Неизвестная кнопка «{button}»',
    'Needs the permissions Screen Recording and Accessibility for {python}': 'Нужны разрешения «Запись экрана» и «Универсальный доступ» для {python}',
    'Device “{name}”: its screen may be seen and controlled (here and by Claude in its tasks)': 'Устройство «{name}»: его экран можно видеть и управлять им (здесь и Claude в задачах)',
    'Device “{name}”: screen control is off': 'Устройство «{name}»: управление экраном выключено',
    'Screen control is off for this device: turn it on in Settings → Devices': 'Управление экраном для этого устройства выключено: включите его в «Настройки → Устройства»',
    'The device “{name}” is offline now': 'Устройство «{name}» сейчас не в сети',
    "This task runs on the owner's computer, and you can see and control its screen with the tools mcp__nightshift-screen__* (screenshot, click, move_mouse, drag, scroll, type_text, key, wait). Use them when the task needs the graphical interface: to run and check an app or a game you build, to look at how something is drawn, to use a program that has no command line. Take a screenshot first and after each action; coordinates are the pixels of the latest screenshot. The owner may be using the computer at the same time: don't close their windows or programs, don't type into windows you didn't open, and leave the screen as you found it when done.": 'Эта задача выполняется на компьютере владельца, и ты можешь видеть его экран и управлять им инструментами mcp__nightshift-screen__* (screenshot, click, move_mouse, drag, scroll, type_text, key, wait). Пользуйся ими, когда задаче нужен графический интерфейс: запустить и проверить приложение или игру, которую ты делаешь, посмотреть, как что-то отрисовано, поработать с программой без командной строки. Сначала сделай снимок экрана и делай новый после каждого действия; координаты — пиксели последнего снимка. Владелец может в это время сам работать за компьютером: не закрывай его окна и программы, не печатай в окна, которые открыл не ты, и в конце оставь экран таким, каким он был.',
    "The server works again": "Сервер снова работает",
    "Device “{name}” works again": "Устройство «{name}» снова работает",
    "The server is paused: nothing runs here until it is resumed": "Сервер на паузе: здесь ничего не запускается, пока его не возобновят",
    "Device “{name}” is paused: nothing runs there until it is resumed": "Устройство «{name}» на паузе: там ничего не запускается, пока его не возобновят",
    " (tasks paused: {n})": " (задач поставлено на паузу: {n})",
    "the server is paused: the task starts when it is resumed": "сервер на паузе: задача запустится, когда его возобновят",
    "the device “{name}” is paused: the task starts when it is resumed": "устройство «{name}» на паузе: задача запустится, когда его возобновят",
    "the device “{name}” is paused": "устройство «{name}» на паузе",
    "the server is paused": "сервер на паузе",
    "The server is paused": "Сервер на паузе",
    "Paused: the device “{name}” is paused; the task goes on in the same session when it is resumed": "На паузе: устройство «{name}» на паузе; задача продолжится в той же сессии, когда его возобновят",
    "Paused: the server is paused; the task goes on in the same session when it is resumed": "На паузе: сервер на паузе; задача продолжится в той же сессии, когда его возобновят",
    "{project}: “{title}” is paused — {reason}": "{project}: «{title}» на паузе — {reason}",
    # the Telegram bot: pausing a machine
    "Pause a machine: the server or a device": "Поставить машину на паузу: сервер или устройство",
    "Resume a paused machine": "Снять машину с паузы",
    "Server": "Сервер",
    "Every machine is already paused. To resume one: /resumedevice": "Все машины уже на паузе. Снять с паузы: /resumedevice",
    "No machine is paused.": "Ни одна машина не на паузе.",
    "Which machine should be paused? Nothing starts there until it is resumed; a running task stops softly and goes on in the same session after the resume.":
        "Какую машину поставить на паузу? Там ничего не запустится, пока пауза не снята; идущая задача мягко остановится и продолжится в той же сессии после снятия паузы.",
    "Which machine should be resumed?": "С какой машины снять паузу?",
    "This device no longer exists.": "Этого устройства больше нет.",
    "“{name}” is paused: nothing starts there until it is resumed.": "«{name}» на паузе: там ничего не запустится, пока пауза не снята.",
    "Tasks paused: {n}.": "Задач поставлено на паузу: {n}.",
    "Resume": "Снять с паузы",
    "“{name}” works again.": "«{name}» снова работает.",
    "Paused": "На паузе",
    "Resumed": "Пауза снята",
    "Machines on pause: {names}": "Машины на паузе: {names}",
}

# Words with Russian plural forms for i18n.plural(): the English singular -> (one, few, many).
RU_PLURALS: dict[str, tuple[str, str, str]] = {}
