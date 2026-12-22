# Совместимость кандидата 0.2.0

| Область | Статус и ограничение |
|---|---|
| Python-host driver | Только Linux, Hermes 0.22.2 release 2026.9.24, commit `d923a5eb487a17c0a68801bba9ef0f56c81040a8`; остальные сборки блокируются до inference. Stamp не доказывает целостность кода. |
| Portable plugin | Пакет содержит методические skills; manifest сам не регистрирует Python runtime hook. Worker использует `skills=[]`. |
| `inherit_profile` | Сохранённый default целевого профиля, не ephemeral `/model` текущего чата. |
| Named provider | Точное имя настроенного custom provider, модель и проверяемые endpoint/API mode, plain bearer и Chat Completions. Не все режимы и провайдеры поддерживаются. |
| Codex Responses | UNSUPPORTED; Codex default не запускает этот MVP напрямую. |
| Reasoning | Не настроенный `inherit` или `omit`; настроенные overrides, `effort` и `disabled` блокируются runtime. `inherit` может передать default Hermes, не доказательство upstream вычисления. |
| Cloud.ru | HTTPS, auth и live inference не тестировались; `cloudru` не объявляется встроенным slug. Не заявляется доступ аккаунта или совместимость модели. |
| loopback fixtures | Синтетические данные и локальные endpoints проверяют отдельные пути, не live provider evidence. |
| native delegation | Отдельная будущая работа, не автоматический fallback. |
| Tools / MCP / mixed routes | Не входят в text-only MVP; одна кампания использует один общий маршрут. |
| Live probes | Встроенных probes нет; любое реальное или потенциально платное обращение требует отдельного согласия. |

Различайте конфигурацию, запись в публичном каталоге, выполненный inference, проверенный tool round trip и принятие конкретного результата. Каждое последующее утверждение требует собственных доказательств; `process_ok` не означает принятие владельцем.
