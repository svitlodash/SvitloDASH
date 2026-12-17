#!/bin/bash
# Saves the admin key for auto-publishing in this Mac's Keychain, for this
# Mac user only. The key is not kept in any file, so a copied folder of the
# program cannot publish. Each person gets their own key (Cloudflare Access →
# Service credentials → Service Tokens); deleting it there stops only them.
cd "$(dirname "$0")"
S=svitlo-watcher
echo
echo "Ключ для автопублікації «Графіків»"
echo "Зберігається у Зв'язці ключів цього Mac, лише для цього користувача."
echo
if security find-generic-password -s $S -a client-secret >/dev/null 2>&1; then
  echo "Ключ уже є. 1 — замінити, 2 — видалити, Enter — вийти."
  read -r -p "> " c
  if [ "$c" = "2" ]; then
    security delete-generic-password -s $S -a client-id >/dev/null 2>&1
    security delete-generic-password -s $S -a client-secret >/dev/null 2>&1
    echo "Ключ видалено. Перезапустіть програму."; read -r -p "Enter — закрити"; exit 0
  fi
  [ "$c" = "1" ] || exit 0
fi
id=""; sec=""
if [ -f robot.env ] && grep -q '^CF_ACCESS_CLIENT_SECRET=.' robot.env; then
  read -r -p "Знайдено файл robot.env з ключем. Перенести ключ звідти й видалити файл? (y/n) " a
  if [ "$a" = "y" ]; then
    id=$(sed -n 's/^CF_ACCESS_CLIENT_ID=//p' robot.env | tr -d ' \r')
    sec=$(sed -n 's/^CF_ACCESS_CLIENT_SECRET=//p' robot.env | tr -d ' \r')
  fi
fi
if [ -z "$sec" ]; then
  read -r -p "Client ID: " id
  read -r -s -p "Client Secret (під час вставки не видно): " sec; echo
fi
id=$(echo "$id" | tr -d ' \r'); sec=$(echo "$sec" | tr -d ' \r')
if [ -z "$id" ] || [ -z "$sec" ]; then echo "Порожньо, нічого не збережено."; read -r -p "Enter — закрити"; exit 1; fi
security add-generic-password -U -s $S -a client-id -l "Графіки: Client ID" -w "$id" &&
security add-generic-password -U -s $S -a client-secret -l "Графіки: Client Secret" -w "$sec" || { echo "Не вдалося зберегти."; read -r -p "Enter — закрити"; exit 1; }
unset sec
if [ -f robot.env ] && [ "$a" = "y" ]; then rm -f robot.env && echo "Файл robot.env видалено."; fi
echo "Ключ збережено у Зв'язці ключів. Перезапустіть програму, і перемикачі «Авто» стануть активними."
read -r -p "Enter — закрити"
