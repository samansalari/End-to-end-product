FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake && rm -rf /var/lib/apt/lists/*
RUN CMAKE_ARGS="-DGGML_NATIVE=OFF" pip install --no-cache-dir llama-cpp-python==0.3.16
COPY worker.py /worker.py
COPY model.gguf /model.gguf
USER 65534:65534
ENTRYPOINT ["python3","-I","-B","/worker.py"]
