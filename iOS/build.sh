#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

PROJECT="SvitloDash.xcodeproj"
SCHEME="SvitloDash"
DERIVED_DATA=".build"
DERIVED_DATA_DEVICE=".build-device"
SIMULATOR="${SIMULATOR:-iPhone 17}"

usage() {
  cat <<'EOF'
Використання: ./build.sh <команда>

Команди:
  generate   Згенерувати Xcode-проєкт з project.yml (потрібен xcodegen)
  simulator  Зібрати Debug для iOS Simulator
  device     Зібрати Release для фізичного iPhone (потрібен DEVELOPMENT_TEAM)
  install    Зібрати Debug і встановити на підключений iPhone (потрібен
             DEVELOPMENT_TEAM)
  test       Прогнати unit + UI тести на simulator
  unit       Лише unit-тести
  ui         Лише UI-тест
  clean      Видалити похідні файли збірки
  all        generate + simulator + test

Змінні оточення:
  SIMULATOR           Ім'я симулятора (за замовчуванням: iPhone 17)
  DEVELOPMENT_TEAM    Ваш Team ID Apple Developer (обов'язковий для
                      device/install)
  DEVICE_UDID         UDID пристрою для install
                      (за замовчуванням: 00008140-001C483A1153401C)
  CONFIGURATION       Debug або Release (для simulator/device)
EOF
}

require_xcodebuild() {
  command -v xcodebuild >/dev/null 2>&1 || {
    echo "Помилка: xcodebuild не знайдено. Встановіть Xcode." >&2
    exit 1
  }
}

generate() {
  if ! command -v xcodegen >/dev/null 2>&1; then
    echo "Помилка: xcodegen не знайдено. Виконайте: brew install xcodegen" >&2
    exit 1
  fi
  xcodegen generate
}

build_simulator() {
  require_xcodebuild
  xcodebuild \
    -project "$PROJECT" -scheme "$SCHEME" \
    -configuration "${CONFIGURATION:-Debug}" \
    -sdk iphonesimulator \
    -destination 'generic/platform=iOS Simulator' \
    -derivedDataPath "$DERIVED_DATA" \
    CODE_SIGNING_ALLOWED=NO \
    build
}

# Для пристрою потрібен ваш Team ID. Жодні сторонні облікові записи не
# використовуються — вказуйте лише команду, якою ви володієте.
DEVICE_UDID="${DEVICE_UDID:-00008140-001C483A1153401C}"

require_team() {
  if [[ -z "${DEVELOPMENT_TEAM:-}" ]]; then
    cat >&2 <<'EOF'
Помилка: не вказано DEVELOPMENT_TEAM.

Потрібен Team ID вашого облікового запису Apple Developer (10 символів).
Приклад:
  DEVELOPMENT_TEAM=XXXXXXXXXX ./build.sh install

Де взяти Team ID: developer.apple.com → Account → Membership details,
або Xcode → Settings → Accounts → ваша команда.

Для симулятора команда не потрібна: ./build.sh simulator
EOF
    exit 1
  fi
  TEAM_ID="$DEVELOPMENT_TEAM"
}

build_device() {
  require_xcodebuild
  require_team
  local destination="${1:-generic/platform=iOS}"
  xcodebuild \
    -project "$PROJECT" -scheme "$SCHEME" \
    -configuration "${CONFIGURATION:-Release}" \
    -destination "$destination" \
    -derivedDataPath "$DERIVED_DATA_DEVICE" \
    -allowProvisioningUpdates \
    CODE_SIGN_STYLE=Automatic \
    DEVELOPMENT_TEAM="$TEAM_ID" \
    build
}

# Збірка Debug для конкретного пристрою + встановлення через devicectl.
# Профіль безкоштовної команди дійсний 7 днів — після цього просто повторіть.
install_device() {
  require_xcodebuild
  command -v xcrun >/dev/null 2>&1 || { echo "Помилка: xcrun не знайдено." >&2; exit 1; }

  CONFIGURATION=Debug build_device "platform=iOS,id=$DEVICE_UDID"

  local app="$DERIVED_DATA_DEVICE/Build/Products/Debug-iphoneos/SvitloDash.app"
  [[ -d "$app" ]] || { echo "Помилка: зібрано не знайдено: $app" >&2; exit 1; }

  echo "Встановлюємо на пристрій ${DEVICE_UDID}…"
  xcrun devicectl device install app --device "$DEVICE_UDID" "$app"

  echo
  echo "Якщо пристрій відмовляється запускати застосунок («неправильний підпис»),"
  echo "підтвердіть профіль розробника на iPhone:"
  echo "  Налаштування → Основні → VPN і керування пристроєм → Програми розробника"
  echo "  → обліковий запис вашої команди → Довіряти."
}

run_tests() {
  require_xcodebuild
  local target="${1:-all}"
  local scope=()
  if [[ "$target" == "unit" ]]; then
    scope=(-only-testing:SvitloDashTests)
  elif [[ "$target" == "ui" ]]; then
    scope=(-only-testing:SvitloDashUITests)
  fi

  local args=(
    -project "$PROJECT"
    -scheme "$SCHEME"
    -configuration Debug
    -destination "platform=iOS Simulator,name=$SIMULATOR"
    -derivedDataPath "$DERIVED_DATA"
    CODE_SIGNING_ALLOWED=NO
  )
  if (( ${#scope[@]} > 0 )); then
    args+=("${scope[@]}")
  fi
  args+=(test)
  xcodebuild "${args[@]}"
}

clean() {
  rm -rf "$DERIVED_DATA" "$DERIVED_DATA_DEVICE"
  echo "Похідні файли збірки видалено."
}

case "${1:-help}" in
  generate) generate ;;
  simulator) build_simulator ;;
  device) build_device ;;
  install) install_device ;;
  test) run_tests all ;;
  unit) run_tests unit ;;
  ui) run_tests ui ;;
  clean) clean ;;
  all) generate; build_simulator; run_tests all ;;
  help|-h|--help|*) usage ;;
esac
