ARG BUILD_FROM
FROM $BUILD_FROM

# De IPTVPi-server is pure Python (standaardbibliotheek); openssl is nodig voor het koppelen met Android-tv's.
ARG IPTVPI_VERSION
RUN apk add --no-cache python3 openssl tzdata \
    && mkdir -p /opt/iptv-player \
    && wget -qO /tmp/app.tgz "https://github.com/brillie007/iptvpi/releases/download/v${IPTVPI_VERSION}/iptv-app-${IPTVPI_VERSION}.tar.gz" \
    && tar xzf /tmp/app.tgz -C /opt/iptv-player \
    && rm /tmp/app.tgz \
    && test -f /opt/iptv-player/iptvplayer/__main__.py

COPY run.sh /run.sh
RUN chmod a+x /run.sh

CMD ["/run.sh"]
