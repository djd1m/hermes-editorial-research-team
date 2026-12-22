# Hermes Editorial Research Team

0.2.0 release candidate: ограниченный provider-neutral text-only workflow для [Hermes Agent](https://github.com/NousResearch/hermes-agent). Статус local-fixture-verified не означает live-проверку Cloud.ru или другого провайдера; результаты итогового архива — в `VERIFICATION.json`, если он присутствует. Это не GitHub Release.

[![Архитектура MVP: общий маршрут, researcher, ручная приёмка и необязательный reviewer](docs/interactive/architecture.svg)](docs/interactive/index.html)

[Установка и архив](docs/INSTALL.md) · [Документация кандидата](docs/README-v2.md) · [Команды](docs/CLI.md) · [Безопасность](docs/SECURITY-v2.md) · [Совместимость](docs/COMPATIBILITY-v2.md) · [Driver feasibility](docs/DRIVER-FEASIBILITY.md)

## Что входит

Один общий утверждённый маршрут, один researcher и необязательный reviewer; reviewer запускается только после ручной hash-bound приёмки результата researcher. Работники получают текст задачи и предоставленные источники, без web/search, terminal, MCP и иных model tools. Bundled skills направляют координатора, но не активируются в worker (`skills=[]`). Это не OS sandbox и не native delegation plugin.

`team.json` и `presets/inherit.json` — v2 примеры наследования сохранённого маршрута профиля, а не текущего временного `/model`. Named custom Chat Completions routes могут работать при выполнении ограничений driver, но универсальная совместимость не заявляется. Codex Responses не поддерживается: Codex default не запустит MVP напрямую. Native delegation, mixed routes и tool-enabled workflows остаются будущей работой.

Для offline plan достаточно Python со стандартной библиотекой. Для doctor/run нужен `--hermes-python` с путём к Python установленного Hermes venv; поддерживается только Linux Hermes 0.22.2 release 2026.9.24, commit `d923a5eb487a17c0a68801bba9ef0f56c81040a8`. Проверяйте путь и build своей установки. Неизвестный build блокируется до inference.

Запускайте команды `scripts/team_runner.py` из корня клона: `plan`, `doctor`, `run`, `accept`, `resume`, `status`; точные аргументы и работа с общим brief описаны в [CLI](docs/CLI.md). `plan_digest` offline-плана не является разрешением на запуск: владелец отдельно утверждает `approval_digest` из doctor и передачу данных провайдеру. `process_ok` не заменяет проверку содержания и ручное принятие.

Статичное SVG-превью ссылается на автономную HTML-схему; скачайте и откройте её локально, поскольку GitHub не исполняет HTML из README. Визуальный язык вдохновлён [tailscale-codex-bootstrap](https://github.com/djd1m/tailscale-codex-bootstrap).

Лицензия: [MIT](LICENSE).
