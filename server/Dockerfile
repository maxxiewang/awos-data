FROM python:3.12-slim
WORKDIR /app
COPY shared shared
COPY server server
ENTRYPOINT ["python", "-m", "server"]
CMD ["serve", "--host", "0.0.0.0"]
