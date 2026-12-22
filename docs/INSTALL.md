# Установка и проверка кандидата

Это сторонний кандидат 0.2.0, не запись проверенного каталога Hermes и не GitHub Release. Сначала изучите [ограничения](COMPATIBILITY-v2.md) и [безопасность](SECURITY-v2.md). Пакет методических skills переносим; execution driver намеренно закреплён за одной проверенной Linux-сборкой Hermes. Реальная совместимость Cloud.ru не подтверждена.

## Архив без изменения профиля

1. Сверьте SHA-256 ZIP с приложенным `SHA256SUMS`. Контрольная сумма обнаруживает расхождение файлов, но не заменяет доверие к источнику.
2. Распакуйте ZIP в новый отдельный каталог. `PACKAGE-SHA256.json` содержит контрольные суммы файлов внутри пакета, кроме самого manifest.
3. Из корня распакованного плагина запустите:

```sh
python3 scripts/team_runner.py --help
python3 scripts/team_runner.py plan --team team.json
hermes plugins validate . --json
hermes plugins doctor . --ci
```

Эти команды не разрешают inference и не активируют bundled skills. Для использования CLI установка плагина в профиль не обязательна. `VERIFICATION.json` фиксирует реально выполненные проверки конкретного кандидата; loopback fixtures не являются live-проверкой провайдера.

## Установить bundled skills через Hermes

Используйте **полный неизменяемый commit SHA из PR**, а не плавающую ветку. Подставьте его вместо строки ниже; контрольная сумма ZIP и commit SHA — разные значения.

```sh
SHA='REPLACE_WITH_FULL_40_CHARACTER_COMMIT_SHA_FROM_PR'
hermes plugins install djd1m/hermes-editorial-research-team --ref "$SHA" --no-enable --no-deps
```

Установка сначала оставляет пакет отключённым. Не обходите предупреждение или отказ штатной проверки безопасности. После проверки установленного содержимого и отдельного решения об активации:

```sh
hermes plugins enable editorial-research-team
```

После изменения toolset/skills используйте `/reset` или новую сессию. Manifest предоставляет методические skills координатору, а не native delegation backend. Команды CLI выполняйте из корня установленного пакета либо отдельного checkout; Python установленного Hermes передавайте через `--hermes-python`, как описано в [CLI](CLI.md). `plan` не требует Hermes Python, `doctor` и inference требуют поддерживаемый host. Существующий профиль не перенастраивается автоматически.

## Проверки разработчика

Из корня пакета с доверенным Python Hermes и системным Python:

```sh
python3 scripts/release_verify.py --help
# HP должен указывать на ваш поддерживаемый Hermes venv, а не на чужой пример.
HP='/absolute/path/to/your/hermes/.venv/bin/python'
"$HP" scripts/release_verify.py --hermes-python "$HP" --stdlib-python python3 --report ./local-verification.json
```

`local-verification.json` оставляйте локально. Полный suite содержит синтетические интеграционные сценарии; неподдерживаемый host не считается пройденной проверкой. Ни одна из этих инструкций не разрешает передачу ваших задач, источников или credentials production-провайдеру. Перед `run` нужны отдельная проверка `doctor` и утверждение передачи данных.
