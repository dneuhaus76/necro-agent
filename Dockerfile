FROM debian:trixie-slim AS base

ARG USER_ID=1000
ARG GROUP_ID=1000
ARG TZ=Europe/Zurich
ARG USR_NAME=ai-agent
ARG APP_DIR=/app
ARG SUPERCRONIC_VERSION=v0.2.51
ARG BASELANG=en_US
ARG SECOND_LANG=de_CH
ARG VERSION=dev

LABEL org.opencontainers.image.authors="Daniel Neuhaus <kueder1@gmx.net>" \
      org.opencontainers.image.vendor="dneuhaus76" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.description="Image for necro agent containers"

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    TERM=xterm-256color \
    TZ=${TZ} \
    LANG=${BASELANG}.UTF-8 \
    LANGUAGE=${BASELANG}:en \
    APP_DIR=${APP_DIR} \
    PATH="$PATH:${APP_DIR}"

RUN apt-get update && apt-get install -yqq --no-install-recommends \
    sudo nano locales git fuse3 curl wget rsync rclone ripgrep fzf jq fd-find tree lsof iputils-ping iproute2 traceroute dnsutils nmap tcpdump procps htop \
    ca-certificates gpg openssh-client tmux sqlite3 build-essential pkg-config python3-pip \
    # --- Kern: HTTP & Parsing (Web, APIs, Monitoring) ---
    python3-requests python3-bs4 python3-lxml python3-httpx \
    python3-chardet python3-xmltodict python3-feedparser \
    # --- Konfig & Struktur ---
    python3-yaml python3-dotenv python3-toml \
    # --- Mail/Termine (Gmail-Triage, Kalender) ---
    python3-icalendar python3-dateutil \
    # --- Google (API statt Web-Session = robuster) ---
    python3-googleapi python3-oauthlib python3-jwt \
    # --- SSH von Python aus (Host-Checks ohne Shell-Overhead) ---
    python3-paramiko \
    # --- Tabellen/Excel (Reports, INBOX-Auswertungen) ---
    python3-pandas python3-openpyxl python3-tabulate \
    # --- Textverarbeitung (Lektorat, Ghostwriting, Digests) ---
    python3-html2text python3-markdown \
    # --- Test & Qualität ---
    python3-pytest python3-cryptography \
    # pinned versions: reproducible builds, no silent supply-chain drift on rebuild
    && pip3 install --break-system-packages "curl_cffi==0.17.1" "Pillow==13.0.0" \
    && ARCH=$(dpkg --print-architecture) \
    && curl -fsSLo /usr/local/bin/supercronic \
        "https://github.com/aptible/supercronic/releases/download/${SUPERCRONIC_VERSION}/supercronic-linux-${ARCH}" \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

RUN groupadd -g ${GROUP_ID} ${USR_NAME} \
    && useradd -l -u ${USER_ID} -g ${GROUP_ID} -m -s /bin/bash ${USR_NAME} \
    && echo "${USR_NAME} ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-${USR_NAME} \
    && chmod 0440 /etc/sudoers.d/90-${USR_NAME} \
    && ln -snf /usr/bin/fdfind /usr/bin/fd \
    && ln -snfv /usr/share/zoneinfo/${TZ} /etc/localtime \
    && sed -i -e "/${BASELANG}.UTF-8/s/^# //g" -e "/${SECOND_LANG}.UTF-8/s/^# //g" /etc/locale.gen \
    && locale-gen \
    && mkdir -p $APP_DIR/modules /workspace \
    && chown -R ${USER_ID}:${GROUP_ID} /workspace && chmod -R 2775 /workspace && chown -R ${USER_ID}:${GROUP_ID} $APP_DIR \
    && chmod +x /usr/local/bin/supercronic

WORKDIR /workspace

# App-Source
COPY /app necro.py VERSION emblem LICENSE $APP_DIR/
COPY /modules $APP_DIR/modules/

HEALTHCHECK --interval=5m --timeout=3s --start-period=30s --retries=3 \
    CMD exit 0

USER ${USR_NAME}

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["/bin/bash"]
