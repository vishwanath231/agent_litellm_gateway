# Sourced by run-local.sh and provision-keys.sh (bash). Loads ./.env WITHOUT executing it: KEY=VALUE lines only,
# inline " # comments" and surrounding quotes stripped; a variable already set in the environment wins.
[ -f .env ] || { echo "litellm: .env missing - copy .env.example and run scripts/generate_secrets.py" >&2; exit 1; }
while IFS= read -r line || [ -n "$line" ]; do
  [[ "$line" =~ ^[[:space:]]*([A-Z0-9_]+)=(.*)$ ]] || continue
  key=${BASH_REMATCH[1]}; val=${BASH_REMATCH[2]}
  [[ "$val" =~ ^[[:space:]]*# ]] && val=""
  val=$(printf '%s' "$val" | sed -E 's/[[:space:]]+#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//; s/^"(.*)"$/\1/; s/^'"'"'(.*)'"'"'$/\1/')
  [ -n "${!key+x}" ] || export "$key=$val"
done < .env
unset key val line
