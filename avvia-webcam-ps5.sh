#!/bin/sh
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
camera='/dev/v4l/by-id/usb-Omnivision_Technologies__Inc._USB_Camera-OV580-video-index0'

if [ ! -c "$camera" ]; then
    if ! lsusb -d 05a9:0580 >/dev/null; then
        printf '%s\n' 'Collega la PS5 HD Camera e riprova.' >&2
        exit 1
    fi
    sudo /usr/bin/python3 "$project/tools/ps5_camera/load.py"
    for attempt in 1 2 3 4 5 6 7 8 9 10; do
        [ ! -c "$camera" ] || break
        sleep 1
    done
fi

if [ ! -c "$camera" ]; then
    printf '%s\n' 'La PS5 HD Camera non è comparsa come dispositivo video.' >&2
    exit 1
fi

printf 'Webcam PS5 pronta (%s).\n' "$(readlink -f -- "$camera")"
printf 'Per avviare NEO con questa webcam, dalla cartella del progetto:\nNEO_CAMERA_DEVICE=%s .venv/bin/python main_productivity.py\n' "$camera"
