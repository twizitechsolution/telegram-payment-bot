const path = require("path");

const rootDir = path.resolve(__dirname, "../..");

module.exports = {
  apps: [
    {
      name: "photext-backend",
      cwd: path.join(rootDir, "backend"),
      script: path.join(rootDir, "backend/.venv/bin/uvicorn"),
      args: "main:app --host 127.0.0.1 --port 8000",
      interpreter: "none",
      autorestart: true,
      watch: false,
      max_memory_restart: "1G",
      env: {
        PYTHONUNBUFFERED: "1",
      },
    },
    {
      name: "photext-frontend",
      cwd: path.join(rootDir, "frontend"),
      script: "npm",
      args: "run start -- -p 3011",
      autorestart: true,
      watch: false,
      max_memory_restart: "1G",
      env: {
        NODE_ENV: "production",
        PORT: "3011",
      },
    },
  ],
};
