#!/usr/bin/env bash
# Option: Card. Colors by role, dark = Catppuccin Mocha on #1e1e2e / light = Latte on #eff1f5.
# * = Latte hue deepened until it reads 4.5:1 or better. Contrast checked with WCAG math.
#   bezel     #6c7086 / #7c7f93   (3.4 / 3.5)   bezel in alarm   #f38ba8 / #d20f39
#   text      #cdd6f4 / #4c4f69   (11.3 / 7.1)  secondary        #a6adc8 / #5c5f77 (7.4 / 5.5)
#   quiet     #9399b2 / #65687e*  (5.8 / 4.8)   gauge track      #585b70 / #9ca0b0 (decorative)
#   calm      #a6e3a1 / #2b7a1e*  (11.0 / 4.8)  warning (amber)  #fab387 / #b84a00* (9.3 / 4.6)
#   alarm     #f38ba8 / #d20f39   (7.1 / 4.8)   branch           #cba6f7 / #8839ef (8.1 / 4.8)
#   ahead ↑   #89b4fa / #1a5fe0*  (7.8 / 4.9)   uncommitted ●    #f9e2af / #8f5c00* (12.9 / 5.0)
#   effort    #b4befe / #4f62d9*  (9.2 / 4.6)   even-burn tick ┿ uses the text color
#   No backgrounds are painted: every color is foreground, so the terminal theme shows through.

# Run: bash statusline/option-card.sh   It follows the macOS appearance, as Ghostty's
# light:/dark: theme does. Force one with JETOS_CARD_APPEARANCE=light or =dark.
# Widths: every emoji carries U+FE0F, which makes it 2 characters and 2 cells; every
# other glyph is 1 and 1. So a line's character count is its width in cells.
# Standard bash 3.2 or later, no dependencies. Every value shown is made up.

set -u

case "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" in
  *UTF-8* | *utf-8* | *UTF8* | *utf8*) ;;
  *) export LC_ALL=en_US.UTF-8 ;;
esac

JC_ESC=$'\033'
JC_VS=$'\xef\xb8\x8f'                # U+FE0F: color-emoji presentation, 2 cells
JC_W=78                              # card width in cells, frame included
JC_BAR=14                            # gauge length in cells

# Nerd Font glyphs. Ghostty embeds Symbols Nerd Font (checked with ghostty +show-face).
JC_IC_FOLDER=$'\xef\x81\xbb'         # U+F07B folder
JC_IC_HOME=$'\xef\x80\x95'           # U+F015 home
JC_IC_BRANCH=$'\xee\x82\xa0'         # U+E0A0 branch (drawn by JetBrains Mono itself)
JC_IC_EFFORT_LOW=$'\xf3\xb0\xa1\xb3' # U+F0873 gauge, needle at rest
JC_IC_EFFORT_MED=$'\xf3\xb0\xa1\xb5' # U+F0875 gauge, needle low
JC_IC_EFFORT_HIGH=$'\xf3\xb0\x8a\x9a' # U+F029A gauge, needle up
JC_IC_EFFORT_FULL=$'\xf3\xb0\xa1\xb4' # U+F0874 gauge, needle pinned

# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------

jetos_card_rgb() { # $1 variable name, $2 hex color; stores the SGR "38;2;r;g;b"
  local hex=${2#\#}
  printf -v "$1" '38;2;%d;%d;%d' "$((16#${hex:0:2}))" "$((16#${hex:2:2}))" "$((16#${hex:4:2}))"
}

jetos_card_appearance() {
  case "${JETOS_CARD_APPEARANCE:-}" in
    light | dark)
      JC_APPEARANCE=$JETOS_CARD_APPEARANCE
      JC_APPEARANCE_FROM="forced by JETOS_CARD_APPEARANCE"
      ;;
    *)
      JC_APPEARANCE_FROM="from the macOS appearance"
      if [ "$(defaults read -g AppleInterfaceStyle 2>/dev/null)" = "Dark" ]; then
        JC_APPEARANCE=dark
      else
        JC_APPEARANCE=light
      fi
      ;;
  esac
}

jetos_card_palette() { # $1 light | dark
  if [ "$1" = light ]; then
    jetos_card_rgb JC_FRAME '#7c7f93';   jetos_card_rgb JC_TEXT '#4c4f69'
    jetos_card_rgb JC_SECOND '#5c5f77';  jetos_card_rgb JC_QUIET '#65687e'
    jetos_card_rgb JC_TRACK '#9ca0b0';   jetos_card_rgb JC_CALM '#2b7a1e'
    jetos_card_rgb JC_WARN '#b84a00';    jetos_card_rgb JC_ALARM '#d20f39'
    jetos_card_rgb JC_BRANCHC '#8839ef'; jetos_card_rgb JC_AHEADC '#1a5fe0'
    jetos_card_rgb JC_DIRTYC '#8f5c00';  jetos_card_rgb JC_EFFORTC '#4f62d9'
  else
    jetos_card_rgb JC_FRAME '#6c7086';   jetos_card_rgb JC_TEXT '#cdd6f4'
    jetos_card_rgb JC_SECOND '#a6adc8';  jetos_card_rgb JC_QUIET '#9399b2'
    jetos_card_rgb JC_TRACK '#585b70';   jetos_card_rgb JC_CALM '#a6e3a1'
    jetos_card_rgb JC_WARN '#fab387';    jetos_card_rgb JC_ALARM '#f38ba8'
    jetos_card_rgb JC_BRANCHC '#cba6f7'; jetos_card_rgb JC_AHEADC '#89b4fa'
    jetos_card_rgb JC_DIRTYC '#f9e2af';  jetos_card_rgb JC_EFFORTC '#b4befe'
  fi
}

# ---------------------------------------------------------------------------
# Line builder. Each span resets first, so no style leaks into the next one.
# JC_CELLS tracks the visible width as the line is built.
# ---------------------------------------------------------------------------

jetos_card_begin() { JC_LINE=""; JC_CELLS=0; }

jetos_card_put() { # $1 SGR ("" = plain), $2 text, $3 cells (default: character count)
  JC_LINE="${JC_LINE}${JC_ESC}[0${1:+;$1}m${2}"
  JC_CELLS=$((JC_CELLS + ${3:-${#2}}))
}

jetos_card_append() { # $1 a built piece, $2 its cells
  JC_LINE="${JC_LINE}$1"
  JC_CELLS=$((JC_CELLS + $2))
}

jetos_card_repeat() { # $1 glyph, $2 count; stores the run in JC_REP
  local count=0
  JC_REP=""
  while [ "$count" -lt "$2" ]; do
    JC_REP="$JC_REP$1"
    count=$((count + 1))
  done
}

jetos_card_emit() { # prints the built line, and says so if it is not the card width
  printf '%s%s[0m\n' "$JC_LINE" "$JC_ESC"
  if [ "$JC_CELLS" -ne "$JC_W" ]; then
    printf '  !! this line is %s cells, the card is %s\n' "$JC_CELLS" "$JC_W"
  fi
}

# ---------------------------------------------------------------------------
# Instruments
# ---------------------------------------------------------------------------

jetos_card_level_color() { # $1 percent; stores the calm/warning/alarm SGR in JC_PICK
  if [ "$1" -ge 80 ]; then
    JC_PICK=$JC_ALARM
  elif [ "$1" -ge 50 ]; then
    JC_PICK=$JC_WARN
  else
    JC_PICK=$JC_CALM
  fi
}

jetos_card_gauge() { # $1 percent, $2 fill SGR, $3 even-burn percent or -1, $4 SGR past the tick
  local fill tick=-1 cell=0 sgr glyph run="" run_sgr=""
  fill=$((($1 * JC_BAR + 50) / 100))
  if [ "$1" -gt 0 ] && [ "$fill" -eq 0 ]; then fill=1; fi
  if [ "$fill" -gt "$JC_BAR" ]; then fill=$JC_BAR; fi
  if [ "$3" -ge 0 ]; then
    tick=$((($3 * JC_BAR + 50) / 100))
    if [ "$tick" -ge "$JC_BAR" ]; then tick=$((JC_BAR - 1)); fi
  fi
  while [ "$cell" -lt "$JC_BAR" ]; do
    glyph="━"
    if [ "$cell" -eq "$tick" ]; then
      sgr=$JC_TEXT
      glyph="┿"
    elif [ "$cell" -lt "$fill" ]; then
      if [ "$tick" -ge 0 ] && [ "$cell" -gt "$tick" ]; then sgr=$4; else sgr=$2; fi
    else
      sgr=$JC_TRACK
    fi
    if [ -n "$run" ] && [ "$sgr" != "$run_sgr" ]; then
      jetos_card_put "$run_sgr" "$run"
      run=""
    fi
    run_sgr=$sgr
    run="$run$glyph"
    cell=$((cell + 1))
  done
  if [ -n "$run" ]; then jetos_card_put "$run_sgr" "$run"; fi
}

jetos_card_effort_icon() { # $1 effort word; stores the gauge glyph in JC_PICK
  case "$1" in
    low) JC_PICK=$JC_IC_EFFORT_LOW ;;
    medium) JC_PICK=$JC_IC_EFFORT_MED ;;
    high) JC_PICK=$JC_IC_EFFORT_HIGH ;;
    *) JC_PICK=$JC_IC_EFFORT_FULL ;;
  esac
}

# ---------------------------------------------------------------------------
# The card: a bezel with the weather set into its top edge, the two gauges,
# then the work row.
# ---------------------------------------------------------------------------

jetos_card_set_bezel() { # the whole frame lights up in the alarm color at 80+ or a red pace
  JC_BEZEL=$JC_FRAME
  if [ "$JC_CTX" -ge 80 ] || [ "$JC_WEEK" -ge 80 ] || [ $((JC_WEEK - JC_PAR)) -ge 25 ]; then
    JC_BEZEL=$JC_ALARM
  fi
}

jetos_card_top() {
  local left left_w right="" right_w=0
  jetos_card_begin
  if [ "$JC_WEATHER" = 1 ]; then
    jetos_card_put "" "$JC_NOW_ICON$JC_VS" 2
    jetos_card_put "$JC_TEXT" " ${JC_TEMP}°"
    jetos_card_put "$JC_SECOND" " $JC_PLACE"
  else
    jetos_card_put "3;$JC_QUIET" "weather pending"
  fi
  left=$JC_LINE
  left_w=$JC_CELLS
  if [ "$JC_WEATHER" = 1 ]; then
    jetos_card_begin
    jetos_card_put "$JC_QUIET" "tomorrow "
    jetos_card_put "" "$JC_NEXT_ICON$JC_VS" 2
    jetos_card_put "$JC_TEXT" " ${JC_HI}°"
    jetos_card_put "$JC_QUIET" "/"
    jetos_card_put "$JC_SECOND" "${JC_LO}°"
    right=$JC_LINE
    right_w=$JC_CELLS
  fi
  jetos_card_begin
  jetos_card_put "$JC_BEZEL" "╭─ "
  jetos_card_append "$left" "$left_w"
  if [ -n "$right" ]; then
    jetos_card_repeat "─" $((JC_W - 8 - left_w - right_w))
    jetos_card_put "$JC_BEZEL" " $JC_REP "
    jetos_card_append "$right" "$right_w"
    jetos_card_put "$JC_BEZEL" " ─╮"
  else
    jetos_card_repeat "─" $((JC_W - 5 - left_w))
    jetos_card_put "$JC_BEZEL" " ${JC_REP}╮"
  fi
  jetos_card_emit
}

jetos_card_row() { # $1 left piece, $2 its cells, $3 right piece, $4 its cells
  local gap=$((JC_W - 6 - $2 - $4))
  if [ "$gap" -lt 1 ]; then gap=1; fi
  jetos_card_begin
  jetos_card_put "$JC_BEZEL" "│  "
  jetos_card_append "$1" "$2"
  jetos_card_repeat " " "$gap"
  jetos_card_put "" "$JC_REP"
  jetos_card_append "$3" "$4"
  jetos_card_put "$JC_BEZEL" "  │"
  jetos_card_emit
}

jetos_card_hero() { # the hero row: CONTEXT and WEEK as bold gauges
  local left left_w week_sgr over caption caption_sgr ahead=$((JC_WEEK - JC_PAR))
  jetos_card_begin
  jetos_card_level_color "$JC_CTX"
  jetos_card_put "1;$JC_PICK" "CONTEXT: $JC_CTX%"
  jetos_card_put "" "  "
  jetos_card_gauge "$JC_CTX" "$JC_PICK" -1 ""
  left=$JC_LINE
  left_w=$JC_CELLS

  jetos_card_level_color "$JC_WEEK"
  week_sgr=$JC_PICK
  over=$week_sgr
  caption="resets $JC_RESET"
  caption_sgr=$JC_QUIET
  if [ "$ahead" -ge 25 ]; then
    over=$JC_ALARM
    caption="out by $JC_OUT"
    caption_sgr="1;$JC_ALARM"
  elif [ "$ahead" -ge 10 ]; then
    over=$JC_WARN
    caption="out by $JC_OUT"
    caption_sgr="1;$JC_WARN"
  fi
  jetos_card_begin
  jetos_card_put "1;$week_sgr" "WEEK: $JC_WEEK%"
  jetos_card_put "" "  "
  jetos_card_gauge "$JC_WEEK" "$week_sgr" "$JC_PAR" "$over"
  jetos_card_put "" "  "
  jetos_card_put "$caption_sgr" "$caption"
  jetos_card_row "$left" "$left_w" "$JC_LINE" "$JC_CELLS"
}

jetos_card_work() { # the work row: place and git on the left, model and effort on the right
  local left left_w path=$JC_DIR icon=$JC_IC_FOLDER attempt
  if [ "$JC_DIR" = "~" ]; then icon=$JC_IC_HOME; fi
  for attempt in full two one; do
    case "$attempt" in
      two) path="…/$(basename "$(dirname "$JC_DIR")")/$(basename "$JC_DIR")" ;;
      one) path="…/$(basename "$JC_DIR")" ;;
    esac
    jetos_card_begin
    jetos_card_put "$JC_QUIET" "$icon "
    jetos_card_put "$JC_TEXT" "$path"
    if [ -n "$JC_BRANCH" ]; then
      jetos_card_put "$JC_BRANCHC" "   $JC_IC_BRANCH $JC_BRANCH"
      if [ "$JC_AHEAD" -gt 0 ]; then jetos_card_put "$JC_AHEADC" " ↑$JC_AHEAD"; fi
      if [ "$JC_DIRTY" = 1 ]; then jetos_card_put "$JC_DIRTYC" " ●"; fi
    fi
    left=$JC_LINE
    left_w=$JC_CELLS
    jetos_card_begin
    jetos_card_put "$JC_SECOND" "$JC_MODEL   "
    jetos_card_effort_icon "$JC_EFFORT"
    jetos_card_put "$JC_EFFORTC" "$JC_PICK $JC_EFFORT"
    if [ $((JC_W - 6 - left_w - JC_CELLS)) -ge 3 ]; then break; fi
  done
  jetos_card_row "$left" "$left_w" "$JC_LINE" "$JC_CELLS"
}

jetos_card_bottom() {
  jetos_card_begin
  jetos_card_repeat "─" $((JC_W - 2))
  jetos_card_put "$JC_BEZEL" "╰${JC_REP}╯"
  jetos_card_emit
}

jetos_card_render() {
  jetos_card_set_bezel
  jetos_card_top
  jetos_card_hero
  jetos_card_work
  jetos_card_bottom
}

# ---------------------------------------------------------------------------
# Preview states
# ---------------------------------------------------------------------------

jetos_card_defaults() {
  JC_WEATHER=1
  JC_NOW_ICON="☀"; JC_TEMP=72; JC_PLACE="Lakewood, CO"
  JC_NEXT_ICON="⛅"; JC_HI=81; JC_LO=58
  JC_CTX=34; JC_WEEK=41; JC_PAR=43; JC_RESET="Thu"; JC_OUT="Tue"
  JC_DIR="~/projects/jetos"; JC_BRANCH="main"; JC_AHEAD=2; JC_DIRTY=1
  JC_MODEL="Opus 5.5"; JC_EFFORT="high"
}

jetos_card_label() { # $1 state name, $2 what it shows
  printf '\n%s[0;1;%sm%s%s[0;%sm  %s%s[0m\n' \
    "$JC_ESC" "$JC_TEXT" "$1" "$JC_ESC" "$JC_QUIET" "$2" "$JC_ESC"
}

jetos_card_main() {
  jetos_card_appearance
  jetos_card_palette "$JC_APPEARANCE"
  printf '%s[0;1;%smOption: Card%s[0m\n' "$JC_ESC" "$JC_TEXT" "$JC_ESC"
  printf '%s[0;%sm%s palette, %s. The ┿ on the WEEK gauge marks an even burn.%s[0m\n' \
    "$JC_ESC" "$JC_QUIET" "$JC_APPEARANCE" "$JC_APPEARANCE_FROM" "$JC_ESC"

  jetos_card_defaults
  jetos_card_label "calm" "everything under 50, weekly burn just under even"
  jetos_card_render

  jetos_card_defaults
  JC_NOW_ICON="⛅"; JC_TEMP=68; JC_NEXT_ICON="🌧"; JC_HI=64; JC_LO=51
  JC_CTX=62; JC_WEEK=67; JC_PAR=71
  JC_DIR="~/projects/jetos/statusline"; JC_BRANCH="design/statusline-card"; JC_AHEAD=0
  JC_EFFORT="xhigh"
  jetos_card_label "warning" "context and weekly 50-79; a long path folds to its last folders"
  jetos_card_render

  jetos_card_defaults
  JC_NOW_ICON="🌩"; JC_TEMP=79; JC_NEXT_ICON="🌧"; JC_HI=70; JC_LO=59
  JC_CTX=88; JC_WEEK=86; JC_PAR=86; JC_AHEAD=5
  JC_EFFORT="max"
  jetos_card_label "alarm" "80 and over: the gauges and the whole bezel turn red"
  jetos_card_render

  jetos_card_defaults
  JC_NOW_ICON="🌙"; JC_TEMP=64; JC_NEXT_ICON="☀"; JC_HI=83; JC_LO=60
  JC_CTX=22; JC_WEEK=41; JC_PAR=29; JC_OUT="Tue"; JC_DIRTY=0
  JC_EFFORT="medium"
  jetos_card_label "pace too fast, amber" "12 points ahead of an even burn"
  jetos_card_render

  jetos_card_defaults
  JC_NOW_ICON="🌫"; JC_TEMP=52; JC_NEXT_ICON="⛅"; JC_HI=66; JC_LO=44
  JC_CTX=31; JC_WEEK=46; JC_PAR=20; JC_OUT="Sun"; JC_AHEAD=0
  JC_EFFORT="low"
  jetos_card_label "pace too fast, red" "26 points ahead: red, and the bezel lights"
  jetos_card_render

  jetos_card_defaults
  JC_WEATHER=0
  jetos_card_label "no weather yet" "before the first reading arrives"
  jetos_card_render

  jetos_card_defaults
  JC_DIR="~"; JC_BRANCH=""
  jetos_card_label "outside a git repo" "just the path; ~ gets the home icon"
  jetos_card_render
  printf '\n'
}

jetos_card_main
