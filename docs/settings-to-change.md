# Source-fix settings

Nothing on the TV was changed. Menu paths are es_MX; MENU is the Settings window that KEY_MENU opens.
Values read on 2026-12-16 unless noted.

| # | Setting | Path | Value now | Wanted |
|---|---------|------|-----------|--------|
| 1 | Auto power off | MENU > General > Ahorro de energía > Apagado autom. | **4 horas** | Off, or the longest option. At 4 h the TV can switch off during a long evening with no remote input |
| 2a | Autorun Smart Hub | MENU > General > Funciones Smart > Ejecución automática de Smart Hub | on | on |
| 2b | Autorun last app | MENU > General > Funciones Smart > Ejecución de la última aplicación | off | off |
| 2c | Autorun Samsung TV Plus | MENU > General > Funciones Smart > Ejecución automática de Samsung TV Plus | off | off |
| 3 | Firmware auto update | MENU > Soporte técnico > Actualización de software > Actualización automática | not read | propose off: every key sequence was calibrated on firmware 2310. Owner decides |
| 4 | Quick-setting tiles | Smart Hub bar > Config. > UP | Subtítulo, Temporizador (positions below) | backup route only, no change |

Because 2a-2c are right, the server's power-on guard is now only a fallback and is off by default.
Firmware updates are reported to revert autorun settings; re-check after one.

## Quick-setting tiles (backup route for captions and sleep)
Left to right: e-Manual, Wi-Fi, Modo de Imagen, Modo Sonido, Salida del sonido, Modo Juego, **Subtítulo (7th)**,
**Temporizador (8th)**, Cuidado del dispositivo, Todos los ajustes. Recorded in docs/menus_raw.md; not re-checked
today. No server routine uses them.

## YouTube app (rail > Configuración)
- Reproducción automática del siguiente video: **Desactivado** already; nothing to change. The setting follows the
  signed-in account. Photo: docs/photos/youtube_autoplay_off.jpg (not in git).
- Vistas previas (previews while browsing): Activado. Not part of the request.
