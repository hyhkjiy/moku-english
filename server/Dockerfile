FROM python:3.12-slim

WORKDIR /app
COPY server/ ./server/

ENV MOKU_HOST=0.0.0.0
ENV MOKU_PORT=18790
ENV MOKU_DATA_DIR=/data
ENV MOKU_VAULT_DIR=/vault

VOLUME ["/data", "/vault"]
EXPOSE 18790

CMD ["python3", "server/app.py"]
