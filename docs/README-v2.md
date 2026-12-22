# Editorial Research Team — 0.2.0 release candidate

Статус: local-fixture-verified на ограниченной тестовой конфигурации, не Cloud.ru live. Итоговый состав проверок и их результаты смотрите в `VERIFICATION.json` итогового архива, если он присутствует; кандидат не является выпуском GitHub Release. Реальную передачу данных и платные вызовы отдельно утверждает владелец.

[![Архитектура: план, проверка маршрута, researcher, ручная приёмка и reviewer](interactive/architecture.svg)](interactive/index.html)

[Интерактивная схема](interactive/index.html) · [CLI](CLI.md) · [Безопасность](SECURITY-v2.md) · [Совместимость](COMPATIBILITY-v2.md) · [Driver feasibility](DRIVER-FEASIBILITY.md)

Откройте скачанный `docs/interactive/index.html` в браузере: страница автономна. GitHub показывает SVG, но не исполняет HTML. Визуальный язык вдохновлён [tailscale-codex-bootstrap](https://github.com/djd1m/tailscale-codex-bootstrap); схема показывает именно этот проект, а не его сетевые свойства.

## Возможности и ограничения

Один общий маршрут для одного researcher и необязательного reviewer, последовательно: исследование → ручная приёмка артефакта по hash → review. `process_ok` не означает принятия содержания. Text-only workers получают только переданные brief, текст задач и принятый результат; web/search, terminal, MCP и model tools отсутствуют. Bundled skills предназначены для методики координатора, автоматически в workers не активируются: `skills=[]`. Это не файловый sandbox.

`inherit_profile` использует сохранённый default целевого профиля, не временный `/model`. Named Chat Completions route требует точного настроенного имени, модели и ожидаемых endpoint/API mode; только поддерживаемый Hermes custom provider с соответствующей авторизацией. Один route не означает совместимость всех провайдеров. Codex Responses UNSUPPORTED: Codex default не запускает этот MVP напрямую. Cloud.ru HTTPS/auth/inference не тестировались. Только reasoning `omit` или не настроенный `inherit`; прочие варианты блокируются runtime, даже если декларация схемы их допускает.

Driver закреплён за Linux, Hermes 0.22.2 release 2026.9.24, commit `d923a5eb487a17c0a68801bba9ef0f56c81040a8`. Другие сборки блокируются до inference. Версионный stamp не является проверкой целостности установленного кода. Portable manifest содержит skills и сам не регистрирует native runtime hook. Native delegation, mixed routes, расширенный DAG и tool-enabled workflows не входят в MVP.

## CLI и согласование

Координатор и offline plan работают на стандартной библиотеке Python. Для doctor и run (а также продолжения кампании) укажите `--hermes-python` с абсолютным путём к Python установленного Hermes venv, а не к произвольному системному Python. Найдите его по документации/способу установки вашего Hermes и проверьте build; не копируйте путь из чужой машины. Примеры запускаются из корня клона. Подробные аргументы и порядок работы с общим brief — в [CLI](CLI.md) и `--help`:

```text
python scripts/team_runner.py plan --help
python scripts/team_runner.py doctor --help
python scripts/team_runner.py run --help
python scripts/team_runner.py accept --help
python scripts/team_runner.py resume --help
python scripts/team_runner.py status --help
```

Сначала offline `plan`, затем `doctor` с тем же team и brief. Offline `plan_digest` фиксирует план, но недостаточен для запуска: владелец должен изучить разрешённый маршрут, данные и ограничения и явно утвердить именно `approval_digest`, возвращённый doctor. Согласие на передачу провайдеру отдельно от публикации. После `run` владелец проверяет текст и hash артефакта и выполняет `accept`; только затем `resume` может запустить reviewer. `status` не заменяет содержательную проверку. При drift конфигурации или неподдерживаемом маршруте остановитесь, не обходите блокировку.

Loopback fixtures и синтетические данные не подтверждают production HTTPS, доступ аккаунта, live inference или качество ответа. Встроенных live probes нет.
