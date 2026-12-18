module.exports = {
  apps: [
    {
      name: "phototext-backend",
      cwd: "./backend",
      script: "./.venv/bin/python",
      args: "-m uvicorn main:app --host 127.0.0.1 --port 8000",
      interpreter: "none",
      autorestart: true,
      max_restarts: 10,
      env: {
        PYTHONUNBUFFERED: "1",
      },
    },
    {
      name: "phototext-frontend",
      cwd: "./frontend",
      script: "npm",
      args: "run start",
      autorestart: true,
      max_restarts: 10,
      env: {
        NODE_ENV: "production",
        PORT: "3011",
      },
    },
  ],
};
