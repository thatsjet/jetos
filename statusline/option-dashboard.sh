#!/usr/bin/env bash
# Option: Dashboard. Colors by role, Latte (light) / Mocha (dark), WCAG ratio on that theme's bg:
#   value text  #4c4f69 7.1 / #cdd6f4 11.3    label  #65687e 4.8 / #9399b2 5.8
#   folder      #1a5fe0 4.9 / #89b4fa 7.8     git    #8839ef 4.8 / #cba6f7 8.1
#   calm fill   #179299 3.3 / #94e2d5 11.0    track  #9ca0b0 2.3 / #585b70 2.5 (decorative)
#   warn        #a15800 4.8 / #fab387 9.3     alarm  #d20f39 4.8 / #f38ba8 7.1
#   alarm chip  #eff1f5 on #d20f39 4.8 / #1e1e2e on #f38ba8 7.1; backgrounds #eff1f5 / #1e1e2e
#   Latte blue and amber are deepened from Catppuccin so text passes 4.5:1 on #eff1f5.
# Usage: bash option-dashboard.sh [light|dark|both]  (default follows the macOS appearance;
#   "both" paints each theme's background so Latte and Mocha can be judged side by side)
# Standard bash 3.2, no dependencies. Every value shown is made up.

set -u

case "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" in
  *UTF-8* | *utf-8* | *UTF8* | *utf8*) ;;
  *) export LC_ALL=en_US.UTF-8 ;;
esac

JD_ESC=$'\033'
JD_LINE=""      # the line being built
JD_COL=0        # its width so far, in terminal cells
JD_BG=""        # "48;2;r;g;b" while painting a theme background, else empty
JD_SWATCH_W=62  # painted width per line in "both" mode

# Grid: [emoji 2][space][LABEL padded to 8] -> meters start at col 11, values at col 12,
# and a second column of details starts at col 31.
JD_LABEL_END=11
JD_VALUE_COL=12
JD_GAUGE_COL=18
JD_DETAIL_COL=31

# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------

jetos_dash_rgb() { # $1 hex without '#'; prints r;g;b
  printf '%d;%d;%d' "0x${1:0:2}" "0x${1:2:2}" "0x${1:4:2}"
}

jetos_dash_palette() { # $1 light | dark
  local bg text label track folder git calm warn alarm
  if [ "$1" = light ]; then
    bg=eff1f5 text=4c4f69 label=65687e track=9ca0b0
    folder=1a5fe0 git=8839ef calm=179299 warn=a15800 alarm=d20f39
    JD_THEME_NAME="Catppuccin Latte (light)"
  else
    bg=1e1e2e text=cdd6f4 label=9399b2 track=585b70
    folder=89b4fa git=cba6f7 calm=94e2d5 warn=fab387 alarm=f38ba8
    JD_THEME_NAME="Catppuccin Mocha (dark)"
  fi
  JD_BG_RGB=$(jetos_dash_rgb "$bg")
  JD_TEXT="38;2;$(jetos_dash_rgb "$text")"
  JD_LABEL="38;2;$(jetos_dash_rgb "$label")"
  JD_TRACK="38;2;$(jetos_dash_rgb "$track")"
  JD_FOLDER="38;2;$(jetos_dash_rgb "$folder")"
  JD_GIT="38;2;$(jetos_dash_rgb "$git")"
  JD_CALM="38;2;$(jetos_dash_rgb "$calm")"
  JD_WARN="38;2;$(jetos_dash_rgb "$warn")"
  JD_ALARM="38;2;$(jetos_dash_rgb "$alarm")"
  JD_CHIP="1;38;2;${JD_BG_RGB};48;2;$(jetos_dash_rgb "$alarm")"
}

jetos_dash_appearance() { # prints light | dark
  if defaults read -g AppleInterfaceStyle 2>/dev/null | grep -qi dark; then
    printf 'dark'
  else
    printf 'light'
  fi
}

# ---------------------------------------------------------------------------
# Drawing. Every span resets first, so no style leaks into the next one.
# ---------------------------------------------------------------------------

jetos_dash_put() { # $1 SGR params ("" = plain), $2 text, $3 width in cells (default: characters)
  local cells=${3:-${#2}}
  JD_LINE="${JD_LINE}${JD_ESC}[0${JD_BG:+;$JD_BG}${1:+;$1}m${2}"
  JD_COL=$((JD_COL + cells))
}

jetos_dash_emoji() { # $1 an emoji; always two cells
  jetos_dash_put "" "$1" 2
}

jetos_dash_pad_to() { # $1 target column, $2 minimum gap (default 0)
  local gap=$(($1 - JD_COL)) spaces
  [ "$gap" -lt "${2:-0}" ] && gap=${2:-0}
  [ "$gap" -le 0 ] && return 0
  printf -v spaces '%*s' "$gap" ''
  jetos_dash_put "" "$spaces"
}

jetos_dash_line_start() { # $1 emoji, $2 label
  JD_LINE="" JD_COL=0
  if [ -n "$JD_BG" ]; then # swatch margin, not counted in the grid
    jetos_dash_put "" "  "
    JD_COL=0
  fi
  jetos_dash_emoji "$1"
  jetos_dash_put "" " "
  jetos_dash_put "$JD_LABEL" "$2"
  jetos_dash_pad_to "$JD_LABEL_END"
}

jetos_dash_line_end() {
  [ -n "$JD_BG" ] && jetos_dash_pad_to "$JD_SWATCH_W"
  printf '%s%s[0m\n' "$JD_LINE" "$JD_ESC"
  JD_LINE="" JD_COL=0
}

# ---------------------------------------------------------------------------
# Meters. calm < 50, warn 50-79, alarm 80+. The number always carries the
# state too: bold in calm and warn, a filled chip in alarm.
# ---------------------------------------------------------------------------

jetos_dash_meter() { # $1 percent 0-100; draws " 34%  ▰▰▰▱▱▱▱▱▱▱" from the label's end
  local pct=$1 fill_role num_role filled i on="" off=""
  if [ "$pct" -ge 80 ]; then
    fill_role=$JD_ALARM
    jetos_dash_put "$JD_CHIP" " ${pct}% "
  else
    if [ "$pct" -ge 50 ]; then
      fill_role=$JD_WARN num_role="1;$JD_WARN"
    else
      fill_role=$JD_CALM num_role="1;$JD_TEXT"
    fi
    jetos_dash_put "" " "
    jetos_dash_put "$num_role" "${pct}%"
  fi
  jetos_dash_pad_to "$JD_GAUGE_COL" 1
  filled=$(((pct + 5) / 10))
  [ "$pct" -gt 0 ] && [ "$filled" -eq 0 ] && filled=1
  [ "$filled" -gt 10 ] && filled=10
  for ((i = 0; i < 10; i++)); do
    if [ "$i" -lt "$filled" ]; then on="${on}▰"; else off="${off}▱"; fi
  done
  jetos_dash_put "$fill_role" "$on"
  jetos_dash_put "$JD_TRACK" "$off"
}

# ---------------------------------------------------------------------------
# The four lines: where you are, this session, this week, outside.
# ---------------------------------------------------------------------------

jetos_dash_folder_line() { # $1 parent path ("~/projects/" or ""), $2 last folder, $3 branch ("" = no repo), $4 unpushed, $5 dirty 0|1
  jetos_dash_line_start "📂" "FOLDER:"
  jetos_dash_pad_to "$JD_VALUE_COL"
  [ -n "$1" ] && jetos_dash_put "$JD_LABEL" "$1"
  jetos_dash_put "1;$JD_FOLDER" "$2"
  if [ -n "$3" ]; then
    jetos_dash_pad_to "$JD_DETAIL_COL" 2
    jetos_dash_put "1;$JD_GIT" "$3"
    [ "$4" -gt 0 ] && jetos_dash_put "$JD_GIT" " ↑$4"
    [ "$5" -eq 1 ] && jetos_dash_put "$JD_GIT" " ●"
  fi
  jetos_dash_line_end
}

jetos_dash_context_line() { # $1 context percent, $2 model, $3 effort
  jetos_dash_line_start "🧠" "CONTEXT:"
  jetos_dash_meter "$1"
  jetos_dash_pad_to "$JD_DETAIL_COL" 2
  jetos_dash_put "1;$JD_TEXT" "$2"
  jetos_dash_put "$JD_LABEL" " · "
  jetos_dash_put "$JD_TEXT" "$3"
  jetos_dash_line_end
}

jetos_dash_week_line() { # $1 week percent, $2 points ahead of an even burn, $3 reset text ("Thu", "9am"), $4 run-out day
  jetos_dash_line_start "📅" "WEEK:"
  jetos_dash_meter "$1"
  jetos_dash_pad_to "$JD_DETAIL_COL" 2
  if [ "$2" -ge 25 ]; then
    jetos_dash_put "1;$JD_ALARM" "out by $4"
  elif [ "$2" -ge 10 ]; then
    jetos_dash_put "1;$JD_WARN" "out by $4"
  else
    jetos_dash_put "$JD_LABEL" "resets "
    jetos_dash_put "$JD_TEXT" "$3"
  fi
  jetos_dash_line_end
}

jetos_dash_weather_line() { # $1 now emoji, $2 temp, $3 place, $4 tomorrow emoji, $5 high, $6 low
  jetos_dash_line_start "$1" "WEATHER:"
  jetos_dash_pad_to "$JD_VALUE_COL"
  jetos_dash_put "1;$JD_TEXT" "${2}°"
  jetos_dash_put "$JD_TEXT" " $3"
  jetos_dash_pad_to "$JD_DETAIL_COL" 2
  jetos_dash_put "$JD_LABEL" "tmrw "
  jetos_dash_emoji "$4"
  jetos_dash_put "" " "
  jetos_dash_put "1;$JD_TEXT" "${5}°"
  jetos_dash_put "$JD_LABEL" "/"
  jetos_dash_put "$JD_TEXT" "${6}°"
  jetos_dash_line_end
}

jetos_dash_weather_pending_line() { # first run: nothing cached yet
  jetos_dash_line_start "🌡️" "WEATHER:"
  jetos_dash_pad_to "$JD_VALUE_COL"
  jetos_dash_put "3;$JD_LABEL" "waiting for the first forecast…"
  jetos_dash_line_end
}

# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------

jetos_dash_heading() { # $1 state name, $2 note
  printf '\n%s[1m%s%s[0m  %s\n' "$JD_ESC" "$1" "$JD_ESC" "$2"
}

jetos_dash_render_states() {
  jetos_dash_heading "calm" "context 34%, week 41% on pace"
  jetos_dash_folder_line "~/projects/" "jetos" "main" 2 1
  jetos_dash_context_line 34 "Opus 5.5" "xhigh"
  jetos_dash_week_line 41 -9 "Thu" ""
  jetos_dash_weather_line "☀️" 72 "Lakewood, CO" "⛅" 75 51

  jetos_dash_heading "warning" "context and weekly 50-79"
  jetos_dash_folder_line "~/projects/acme/" "acme-app" "fix/login-timeout" 0 1
  jetos_dash_context_line 63 "Opus 5.5" "high"
  jetos_dash_week_line 58 -6 "Thu" ""
  jetos_dash_weather_line "🌙" 64 "Lakewood, CO" "🌧️" 68 49

  jetos_dash_heading "alarm" "context and weekly 80+ (reset under a day away reads as a time)"
  jetos_dash_folder_line "~/projects/" "jetos" "main" 0 0
  jetos_dash_context_line 87 "Opus 5.5" "max"
  jetos_dash_week_line 92 -2 "9am" ""
  jetos_dash_weather_line "🌩️" 81 "Lakewood, CO" "🌦️" 77 58

  jetos_dash_heading "pace too fast" "10+ points ahead of an even burn: amber"
  jetos_dash_folder_line "~/projects/" "jetos" "main" 2 1
  jetos_dash_context_line 22 "Opus 5.5" "medium"
  jetos_dash_week_line 41 12 "Thu" "Tue"
  jetos_dash_weather_line "⛅" 70 "Lakewood, CO" "☀️" 76 52

  jetos_dash_heading "pace too fast" "25+ points ahead: red"
  jetos_dash_folder_line "~/projects/" "jetos" "main" 2 1
  jetos_dash_context_line 22 "Opus 5.5" "medium"
  jetos_dash_week_line 46 26 "Thu" "Sun"
  jetos_dash_weather_line "⛅" 70 "Lakewood, CO" "☀️" 76 52

  jetos_dash_heading "no weather yet" "first run, nothing cached"
  jetos_dash_folder_line "~/projects/" "jetos" "main" 0 0
  jetos_dash_context_line 3 "Opus 5.5" "low"
  jetos_dash_week_line 41 -9 "Thu" ""
  jetos_dash_weather_pending_line

  jetos_dash_heading "outside a git repo" "just the path"
  jetos_dash_folder_line "~/Downloads/" "invoices" "" 0 0
  jetos_dash_context_line 34 "Opus 5.5" "xhigh"
  jetos_dash_week_line 41 -9 "Thu" ""
  jetos_dash_weather_line "☀️" 72 "Lakewood, CO" "⛅" 75 51
}

jetos_dash_render() { # $1 light | dark | both | ""
  local mode=${1:-}
  printf '%s[1mOption: Dashboard%s[0m\n' "$JD_ESC" "$JD_ESC"
  case "$mode" in
    both)
      for mode in light dark; do
        jetos_dash_palette "$mode"
        JD_BG="48;2;${JD_BG_RGB}"
        printf '\n%s[4m%s, background painted%s[0m\n' "$JD_ESC" "$JD_THEME_NAME" "$JD_ESC"
        jetos_dash_render_states
      done
      ;;
    light | dark)
      jetos_dash_palette "$mode"
      printf '%s (forced)\n' "$JD_THEME_NAME"
      jetos_dash_render_states
      ;;
    *)
      mode=$(jetos_dash_appearance)
      jetos_dash_palette "$mode"
      printf '%s, from the macOS appearance. Also: light | dark | both\n' "$JD_THEME_NAME"
      jetos_dash_render_states
      ;;
  esac
}

jetos_dash_render "${1:-}"
