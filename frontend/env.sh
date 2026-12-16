#!/bin/sh

# Script used to inject runtime environment variables
# for React applications served by Nginx

# Path to the generated JavaScript config file
CONFIG_FILE="/usr/share/nginx/html/env-config.js"

# Escape a value for safe inclusion in a double-quoted JavaScript string
escape_js() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/\r/\\r/g' -e 's/\n/\\n/g'
}

# Generate the config file with environment variables
cat <<EOF > "$CONFIG_FILE"
window.ENV = {
  VITE_API_URL: "$(escape_js "${VITE_API_URL:-/api/v1}")",
  ENABLE_MAP: "$(escape_js "${ENABLE_MAP:-false}")",
  ENABLE_PLACES: "$(escape_js "${ENABLE_PLACES:-true}")",
  ENABLE_MOVIES: "$(escape_js "${ENABLE_MOVIES:-true}")",
  ENABLE_SERIES: "$(escape_js "${ENABLE_SERIES:-true}")",
  ENABLE_BOOKS: "$(escape_js "${ENABLE_BOOKS:-true}")",
  ENABLE_VIDEOGAMES: "$(escape_js "${ENABLE_VIDEOGAMES:-true}")",
  ENABLE_PEOPLE: "$(escape_js "${ENABLE_PEOPLE:-true}")",
};
EOF

echo "Variables de entorno configuradas:"
cat "$CONFIG_FILE"

# Important: this script runs before Nginx starts
# because it lives in /docker-entrypoint.d/
