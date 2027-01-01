FROM python:3.12-alpine
LABEL org.opencontainers.image.source="https://github.com/maxxiewang/awos-data"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AWOS_DB=/state/awos.sqlite3
WORKDIR /app
COPY shared/*.py ./shared/
COPY server/*.py ./server/
ENTRYPOINT ["python", "-m", "server"]
CMD ["serve", "--host", "0.0.0.0"]
COPY server/index.html server/replay.js server/momentum* ./server/
COPY server/icons/ ./server/icons/
