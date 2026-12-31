FROM python:3.13-slim


ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1


RUN apt-get update && apt-get install -y --no-install-recommends g++ \
    && rm -rf /var/lib/apt/lists/*


# Precompile bits/stdc++.h once with the exact flags runner.py uses for faster C++20 builds.
RUN mkdir -p /opt/pch/bits \
    && g++ -std=c++20 -DLOCAL -O1 -x c++-header "$(find /usr/include -name 'stdc++.h' -path '*bits*' | head -1)" -o /opt/pch/bits/stdc++.h.gch


RUN useradd -m -u 10001 appuser
WORKDIR /app


COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt


COPY . .
# Code stays owned by root and read-only to appuser so submitted C++ cannot modify the app.
RUN chmod -R u=rwX,go=rX /app


USER appuser
EXPOSE 7860


CMD ["sh", "-c", "exec uvicorn server:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]
