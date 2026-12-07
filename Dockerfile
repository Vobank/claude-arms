# arms as a container, for MCP directories such as Glama that start the server and list its tools. In a Linux
# container arms cannot drive Windows: it starts, answers the MCP handshake and lists its tools, and its world tools
# report that no world is reachable. Real use: Windows with Windows Sandbox or a VM (see README). MCP over stdio:
# docker run -i --rm <image>
FROM python:3.12-slim
WORKDIR /app
COPY claude_arms ./claude_arms
RUN useradd --create-home app
USER app
ENV PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python", "-E", "-s", "-m", "claude_arms"]
