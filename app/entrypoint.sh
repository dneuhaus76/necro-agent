#!/bin/bash
if [ "${NECRO_SUPERCRONIC_ENTRYPOINT:-0}" = "1" ]; then
    mkdir -p /home/ai-agent/logs
    nohup /usr/local/bin/supercronic /home/ai-agent/config/supercronic/crontab >> /home/ai-agent/logs/supercronic.log 2>&1 &
fi

#if [ $# -eq 0 ]; then exec /bin/bash else exec "$@" fi
exec "$@"
