#!/usr/bin/env bash
# Option: Chips. Rounded pills; each pairs a deep Catppuccin Latte head with its pastel Mocha body.
# Ink       dark #11111b (Mocha crust) on every fill; white #ffffff on the blue and mauve heads only
# Workspace head #1e66f5 (white 4.9:1)   body #89b4fa (8.9:1)
# Model     head #8839ef (white 5.4:1)   body #cba6f7 (9.2:1)   unlit effort bar #9a7ed6
# Calm      meter fill #40a02b (5.6:1)   track #8fd18a (10.4:1)
# Warning   meter fill #df8e1d (7.2:1)   track #efb755 (10.3:1)
# Alarm     meter fill #e64553 (4.8:1)   track #f38ba8 (8.1:1)   ink turns bold
# Weather   head #7f849c (5.1:1)         body #bcc0cc (10.3:1)  (neutral, so the emoji carry the colour)
# Ratios are ink on fill. Every fill stays visible on Latte #eff1f5 and on Mocha #1e1e2e.
# Run: bash statusline/option-chips.sh  (bash 3.2+, no dependencies; every value shown is made up)

set -u

case "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" in
  *UTF-8* | *utf-8* | *UTF8* | *utf8*) ;;
  *) export LC_ALL=en_US.UTF-8 ;;
esac

JETOS_CHIPS_ESC=$'\033'
JETOS_CHIPS_CAP_LEFT=$'\xee\x82\xb6'  # U+E0B6, Ghostty draws it as a sprite
JETOS_CHIPS_CAP_RIGHT=$'\xee\x82\xb4' # U+E0B4
JETOS_CHIPS_BRANCH=$'\xee\x82\xa0'    # U+E0A0, from Ghostty's built-in Symbols Nerd Font

JETOS_CHIPS_INK_DARK=11111b
JETOS_CHIPS_INK_LIGHT=ffffff
JETOS_CHIPS_WORK_HEAD=1e66f5
JETOS_CHIPS_WORK_BODY=89b4fa
JETOS_CHIPS_MODEL_HEAD=8839ef
JETOS_CHIPS_MODEL_BODY=cba6f7
JETOS_CHIPS_MODEL_UNLIT=9a7ed6
JETOS_CHIPS_CALM_FILL=40a02b
JETOS_CHIPS_CALM_TRACK=8fd18a
JETOS_CHIPS_WARN_FILL=df8e1d
JETOS_CHIPS_WARN_TRACK=efb755
JETOS_CHIPS_ALARM_FILL=e64553
JETOS_CHIPS_ALARM_TRACK=f38ba8
JETOS_CHIPS_SKY_HEAD=7f849c
JETOS_CHIPS_SKY_BODY=bcc0cc

JETOS_CHIPS_CONTEXT_WIDTH=20
JETOS_CHIPS_WEEKLY_WIDTH=28
JETOS_CHIPS_LINE=""

# ---------------------------------------------------------------------------
# Drawing primitives. Every span resets first, so no style leaks.
# ---------------------------------------------------------------------------

jetos_chips_rgb() { # $1 hex -> "r;g;b"
  printf '%d;%d;%d' "0x${1:0:2}" "0x${1:2:2}" "0x${1:4:2}"
}

jetos_chips_paint() { # $1 ink hex, $2 fill hex, $3 text, $4 extra SGR (optional)
  local attrs="${4:-}"
  JETOS_CHIPS_LINE="${JETOS_CHIPS_LINE}${JETOS_CHIPS_ESC}[0${attrs:+;$attrs};38;2;$(jetos_chips_rgb "$1");48;2;$(jetos_chips_rgb "$2")m${3}${JETOS_CHIPS_ESC}[0m"
}

jetos_chips_cap() { # $1 left|right, $2 fill hex the cap rounds off
  local glyph="$JETOS_CHIPS_CAP_LEFT"
  [ "$1" = right ] && glyph="$JETOS_CHIPS_CAP_RIGHT"
  JETOS_CHIPS_LINE="${JETOS_CHIPS_LINE}${JETOS_CHIPS_ESC}[0;38;2;$(jetos_chips_rgb "$2")m${glyph}${JETOS_CHIPS_ESC}[0m"
}

jetos_chips_gap() {
  JETOS_CHIPS_LINE="${JETOS_CHIPS_LINE} "
}

jetos_chips_flush() {
  printf '%s\n' "$JETOS_CHIPS_LINE"
  JETOS_CHIPS_LINE=""
}

# ---------------------------------------------------------------------------
# Rules.
# ---------------------------------------------------------------------------

jetos_chips_level_for_percent() { # $1 percent -> calm | warning | alarm
  if [ "$1" -ge 80 ]; then echo alarm
  elif [ "$1" -ge 50 ]; then echo warning
  else echo calm
  fi
}

jetos_chips_level_for_pace() { # $1 points ahead of an even burn
  if [ "$1" -ge 25 ]; then echo alarm
  elif [ "$1" -ge 10 ]; then echo warning
  else echo calm
  fi
}

jetos_chips_worse_level() { # $1 $2 levels -> the worse one
  case "$1$2" in
    *alarm*) echo alarm ;;
    *warning*) echo warning ;;
    *) echo calm ;;
  esac
}

jetos_chips_short_path() { # keeps the last two folders once a path passes 30 columns
  local full="$1" base parent
  if [ "${#full}" -le 30 ]; then echo "$full"; return; fi
  base="${full##*/}"
  parent="${full%/*}"
  parent="${parent##*/}"
  echo "…/${parent}/${base}"
}

# ---------------------------------------------------------------------------
# Chips.
# ---------------------------------------------------------------------------

jetos_chips_workspace() { # $1 path, $2 branch ("" outside a repo), $3 unpushed, $4 dirty 0|1
  local body
  jetos_chips_cap left "$JETOS_CHIPS_WORK_HEAD"
  jetos_chips_paint "$JETOS_CHIPS_INK_LIGHT" "$JETOS_CHIPS_WORK_HEAD" " $(jetos_chips_short_path "$1") " 1
  if [ -z "$2" ]; then
    jetos_chips_cap right "$JETOS_CHIPS_WORK_HEAD"
    return
  fi
  local branch="$2"
  [ "${#branch}" -gt 20 ] && branch="${branch:0:19}…"
  body=" ${JETOS_CHIPS_BRANCH} ${branch}"
  [ "$3" -gt 0 ] && body="${body} ↑$3"
  [ "$4" = 1 ] && body="${body} ●"
  jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$JETOS_CHIPS_WORK_BODY" "${body} "
  jetos_chips_cap right "$JETOS_CHIPS_WORK_BODY"
}

jetos_chips_model() { # $1 model name, $2 effort: low | medium | high | xhigh | max
  local lit=0 bars="▁▂▃▅▇" i
  case "$2" in
    low) lit=1 ;; medium) lit=2 ;; high) lit=3 ;; xhigh) lit=4 ;; max) lit=5 ;;
  esac
  jetos_chips_cap left "$JETOS_CHIPS_MODEL_HEAD"
  jetos_chips_paint "$JETOS_CHIPS_INK_LIGHT" "$JETOS_CHIPS_MODEL_HEAD" " $1 " 1
  jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$JETOS_CHIPS_MODEL_BODY" " $2 "
  i=0
  while [ "$i" -lt 5 ]; do
    if [ "$i" -lt "$lit" ]; then
      jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$JETOS_CHIPS_MODEL_BODY" "${bars:$i:1}"
    else
      jetos_chips_paint "$JETOS_CHIPS_MODEL_UNLIT" "$JETOS_CHIPS_MODEL_BODY" "${bars:$i:1}"
    fi
    i=$((i + 1))
  done
  jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$JETOS_CHIPS_MODEL_BODY" " "
  jetos_chips_cap right "$JETOS_CHIPS_MODEL_BODY"
}

jetos_chips_meter() { # $1 label, $2 percent, $3 level, $4 width in cells
  local label="$1" pct="$2" width="$4" fill track attrs="" text cells
  case "$3" in
    alarm) fill=$JETOS_CHIPS_ALARM_FILL track=$JETOS_CHIPS_ALARM_TRACK attrs=1 ;;
    warning) fill=$JETOS_CHIPS_WARN_FILL track=$JETOS_CHIPS_WARN_TRACK ;;
    *) fill=$JETOS_CHIPS_CALM_FILL track=$JETOS_CHIPS_CALM_TRACK ;;
  esac
  cells=$(((pct * width + 50) / 100))
  [ "$pct" -gt 0 ] && [ "$cells" -lt 1 ] && cells=1
  [ "$cells" -gt "$width" ] && cells=$width
  text=" $label"
  while [ "${#text}" -lt "$width" ]; do text="$text "; done
  if [ "$cells" -gt 0 ]; then
    jetos_chips_cap left "$fill"
    jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$fill" "${text:0:$cells}" "$attrs"
  else
    jetos_chips_cap left "$track"
  fi
  if [ "$cells" -lt "$width" ]; then
    jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$track" "${text:$cells}" "$attrs"
    jetos_chips_cap right "$track"
  else
    jetos_chips_cap right "$fill"
  fi
}

jetos_chips_weather_pill() { # $1 head text, $2 body text
  jetos_chips_cap left "$JETOS_CHIPS_SKY_HEAD"
  jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$JETOS_CHIPS_SKY_HEAD" " $1 " 1
  jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$JETOS_CHIPS_SKY_BODY" " $2 "
  jetos_chips_cap right "$JETOS_CHIPS_SKY_BODY"
}

jetos_chips_weather() { # $1 icon ("" = no reading yet), $2 temp, $3 place, $4 tomorrow icon, $5 high, $6 low
  if [ -z "$1" ]; then
    jetos_chips_cap left "$JETOS_CHIPS_SKY_BODY"
    jetos_chips_paint "$JETOS_CHIPS_INK_DARK" "$JETOS_CHIPS_SKY_BODY" " no weather yet " 3
    jetos_chips_cap right "$JETOS_CHIPS_SKY_BODY"
    return
  fi
  jetos_chips_weather_pill "$1 $2°" "$3"
  jetos_chips_gap
  jetos_chips_weather_pill "$4 $5°/$6°" "tomorrow"
}

# ---------------------------------------------------------------------------
# One full statusline: workspace + model, then the two meters, then weather.
# ---------------------------------------------------------------------------

jetos_chips_render() {
  # $1 path $2 branch $3 unpushed $4 dirty $5 model $6 effort
  # $7 context% $8 weekly% $9 points ahead of even burn $10 reset day $11 run-out day
  # $12 icon $13 temp $14 place $15 tomorrow icon $16 high $17 low
  local weekly_level weekly_text
  jetos_chips_workspace "$1" "$2" "$3" "$4"
  jetos_chips_gap
  jetos_chips_model "$5" "$6"
  jetos_chips_flush

  jetos_chips_meter "CONTEXT: $7%" "$7" "$(jetos_chips_level_for_percent "$7")" "$JETOS_CHIPS_CONTEXT_WIDTH"
  jetos_chips_gap
  weekly_level=$(jetos_chips_worse_level "$(jetos_chips_level_for_percent "$8")" "$(jetos_chips_level_for_pace "$9")")
  if [ "$9" -ge 10 ]; then weekly_text="WEEKLY: $8% · out by ${11}"
  else weekly_text="WEEKLY: $8% · resets ${10}"
  fi
  jetos_chips_meter "$weekly_text" "$8" "$weekly_level" "$JETOS_CHIPS_WEEKLY_WIDTH"
  jetos_chips_flush

  jetos_chips_weather "${12}" "${13}" "${14}" "${15}" "${16}" "${17}"
  jetos_chips_flush
}

jetos_chips_label() { # $1 state, $2 note
  printf '\n%s[1m%s%s[0m  %s[2m%s%s[0m\n' "$JETOS_CHIPS_ESC" "$1" "$JETOS_CHIPS_ESC" "$JETOS_CHIPS_ESC" "$2" "$JETOS_CHIPS_ESC"
}

# ---------------------------------------------------------------------------
# The preview.
# ---------------------------------------------------------------------------

printf '%s[1mOption: Chips%s[0m\n' "$JETOS_CHIPS_ESC" "$JETOS_CHIPS_ESC"

jetos_chips_label "calm" "context and weekly under 50%, even pace"
jetos_chips_render "~/projects/jetos" "main" 2 1 "Opus 5.5" xhigh \
  34 41 3 Thu Tue "☀️" 72 "Lakewood, CO" "⛅" 88 64

jetos_chips_label "warning" "context 62%, weekly 58%: the meters turn amber"
jetos_chips_render "~/projects/jetos/statusline" "feat/chips" 0 1 "Opus 5.5" high \
  62 58 4 Thu Wed "🌙" 68 "Lakewood, CO" "🌧️" 71 59

jetos_chips_label "alarm" "context 86%, weekly 83%: red, bold"
jetos_chips_render "~/projects/jetos" "main" 5 0 "Opus 5.5" max \
  86 83 6 Thu Wed "⛅" 79 "Lakewood, CO" "🌩️" 84 70

jetos_chips_label "pace too fast" "weekly 41%, 12 points ahead of an even burn: amber"
jetos_chips_render "~/projects/jetos" "main" 0 0 "Opus 5.5" medium \
  27 41 12 Thu Tue "☀️" 91 "Lakewood, CO" "☀️" 95 70

jetos_chips_label "pace too fast" "weekly 47%, 28 points ahead: red"
jetos_chips_render "~/projects/jetos" "main" 0 0 "Opus 5.5" xhigh \
  27 47 28 Thu Mon "☀️" 91 "Lakewood, CO" "☀️" 95 70

jetos_chips_label "no weather yet" "first reading has not arrived"
jetos_chips_render "~/projects/jetos" "main" 1 0 "Opus 5.5" low \
  12 41 3 Thu Tue "" "" "" "" "" ""

jetos_chips_label "outside a git repo" "just the path"
jetos_chips_render "~/Downloads" "" 0 0 "Opus 5.5" xhigh \
  34 41 3 Thu Tue "❄️" 31 "Leadville, CO" "🌫️" 38 22
