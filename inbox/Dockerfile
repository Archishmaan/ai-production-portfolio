FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1
COPY server.py .
RUN useradd --system app
USER app
CMD ["python", "server.py"]
