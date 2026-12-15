FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bedrock_bridge.py .

RUN useradd -m -u 1000 bridge
USER bridge

ENV BRIDGE_HOST=0.0.0.0 BRIDGE_PORT=8765
EXPOSE 8765
CMD ["python", "bedrock_bridge.py"]
