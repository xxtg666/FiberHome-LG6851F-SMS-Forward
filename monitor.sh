#!/bin/sh

echo "[SMS-Monitor] Script started. Waiting for ubus events..."

ubus listen | while read -r line; do
    echo "[Raw-Event] $line"
    case "$line" in
        *cpe_new_sms_notify*)
            echo "[Match-Hit] Event detected! Executing sms.sh..."
            /data/sms/sms.sh
            ;;
    esac
done

echo "[SMS-Monitor] Process exited."