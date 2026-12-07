#!/usr/bin/env bash
# Show every statusline design option, one after another, in this terminal's real colors.
# Run it in a cmux pane once in light mode and once in dark (System Settings > Appearance):
#   bash ~/projects/jetos/statusline/preview.sh
jetos_statusline_preview_dir="$(cd "$(dirname "$0")" && pwd)"
for jetos_statusline_preview_option in chips dashboard card; do
  printf '\n'
  bash "$jetos_statusline_preview_dir/option-$jetos_statusline_preview_option.sh"
done
printf '\n'
