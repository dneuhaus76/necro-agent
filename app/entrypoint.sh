#!/bin/bash
# Runs for every `docker run` (bash, python, any command) - the ENTRYPOINT is in front.
# docker exec does NOT pass through here; supercronic then only runs if it was
# started at container creation with NECRO_SUPERCRONIC_ENTRYPOINT=1.
if [ "${NECRO_SUPERCRONIC_ENTRYPOINT:-0}" = "1" ]; then
    CRONTAB=/home/ai-agent/config/supercronic/crontab
    mkdir -p /home/ai-agent/logs
    # without the crontab file supercronic dies instantly and silently in the log;
    # say it where a person looks first (stderr of this shell)
    if [ ! -f "$CRONTAB" ]; then
        echo "entrypoint: $CRONTAB not found - supercronic NOT started (mount missing?)" >&2
    else
        nohup /usr/local/bin/supercronic "$CRONTAB" >> /home/ai-agent/logs/supercronic.log 2>&1 &
    fi
fi

#if [ $# -eq 0 ]; then exec /bin/bash else exec "$@" fi
exec "$@"
