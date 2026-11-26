import express, { type Express, type Request, type Response } from "express";
import cors from "cors";
import pinoHttp from "pino-http";
import router from "./routes";
import { logger } from "./lib/logger";
import { fileURLToPath } from "url";
import path from "path";
import fs from "fs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const WORKSPACE_ROOT = path.resolve(__dirname, "../../..");

const app: Express = express();

app.use(
  pinoHttp({
    logger,
    serializers: {
      req(req) {
        return {
          id: req.id,
          method: req.method,
          url: req.url?.split("?")[0],
        };
      },
      res(res) {
        return {
          statusCode: res.statusCode,
        };
      },
    },
  }),
);
app.use(cors());
app.use(express.json());
app.use(express.urlencoded({ extended: true }));

app.get("/market", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "market_ui.html");
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    res.status(404).send("market_ui.html not found");
  }
});
app.get("/stocks.json", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "stocks.json");
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    res.json([]);
  }
});
app.get("/portfolios.json", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "portfolios.json");
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    res.json({});
  }
});
app.get("/hub", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "hub.html");
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    res.status(404).send("hub not found");
  }
});
app.get("/business", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "business.html");
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    res.status(404).send("business.html not found");
  }
});
app.get("/empire", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "empire.html");
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    res.status(404).send("empire.html not found");
  }
});
app.get("/garage", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "garage.html");
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    res.status(404).send("garage.html not found");
  }
});
app.get("/football", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "football.html");
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    res.status(404).send("football.html not found");
  }
});
function serveJsonFile(res: Response, filename: string, fallback: unknown) {
  const file = path.join(WORKSPACE_ROOT, filename);
  if (fs.existsSync(file)) {
    res.setHeader("Content-Type", "application/json");
    res.sendFile(file);
  } else {
    res.json(fallback);
  }
}

app.get("/stocks.json", (_req, res) => serveJsonFile(res, "stocks.json", {}));
app.get("/portfolios.json", (_req, res) =>
  serveJsonFile(res, "portfolios.json", {}),
);
app.get("/economy.json", (_req, res) => serveJsonFile(res, "economy.json", {}));
app.get("/users.json", (_req, res) => serveJsonFile(res, "economy.json", {}));
app.get("/newslog.json", (_req, res) => serveJsonFile(res, "newslog.json", []));
app.use("/uploads", express.static(path.join(WORKSPACE_ROOT, "uploads")));

app.get("/", (_req: Request, res: Response) => {
  res.send(`<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Bot Status</title>
  <style>
    * { margin: 0; padding: 0; box-sizing: border-box; }
    body { background: #0d1117; color: #e6edf3; font-family: 'Segoe UI', sans-serif; display: flex; align-items: center; justify-content: center; min-height: 100vh; }
    .card { background: #161b22; border: 1px solid #30363d; border-radius: 12px; padding: 40px 48px; max-width: 480px; width: 100%; text-align: center; }
    .dot { display: inline-block; width: 12px; height: 12px; border-radius: 50%; background: #3fb950; margin-right: 8px; box-shadow: 0 0 8px #3fb950; animation: pulse 2s infinite; }
    @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.5} }
    h1 { font-size: 1.6rem; margin: 16px 0 8px; }
    .sub { color: #8b949e; font-size: 0.95rem; margin-bottom: 28px; }
    .badge { display: inline-block; background: #21262d; border: 1px solid #30363d; border-radius: 6px; padding: 6px 14px; font-size: 0.85rem; color: #8b949e; margin: 4px; }
    .badge span { color: #e6edf3; font-weight: 600; }
  </style>
</head>
<body>
  <div class="card">
    <div><span class="dot"></span><strong style="color:#3fb950">Online</strong></div>
    <h1>🤖 Discord Bot</h1>
    <p class="sub">Deadshot Tracker + Roaster Engine</p>
    <div class="badge">Stat Receiver <span>/api/match_submit</span></div>
    <div class="badge">Health <span>/api/healthz</span></div>
  </div>
</body>
</html>`);
});

app.use("/api", router);

import marketRouter from "./routes/market.js";
app.use(marketRouter);

import bizRouter from "./routes/biz.js";
app.use(bizRouter);

import empireRouter from "./routes/empire.js";
app.use(empireRouter);

import garageRouter from "./routes/garage.js";
app.use(garageRouter);

import footballRouter from "./routes/football.js";
app.use(footballRouter);

import craftRouter from "./routes/craft.js";
app.use(craftRouter);

import sanjayRouter from "./routes/sanjay.js";
app.use(sanjayRouter);

import spacegameRouter from "./routes/spacegame.js";
app.use(spacegameRouter);

app.get("/craft", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "craft.html");
  if (fs.existsSync(file)) res.sendFile(file);
  else res.status(404).send("craft.html not found");
});

app.get("/admin", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "admin.html");
  if (fs.existsSync(file)) res.sendFile(file);
  else res.status(404).send("admin.html not found");
});

app.get("/trade", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "trade.html");
  if (fs.existsSync(file)) res.sendFile(file);
  else res.status(404).send("trade.html not found");
});

app.get("/season", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "season.html");
  if (fs.existsSync(file)) res.sendFile(file);
  else res.status(404).send("season.html not found");
});

app.get("/space_game", (_req: Request, res: Response) => {
  const file = path.join(WORKSPACE_ROOT, "space_game.html");
  if (fs.existsSync(file)) res.sendFile(file);
  else res.status(404).send("space_game.html not found");
});

import adminRouter from "./routes/admin.js";
app.use(adminRouter);

import seasonRouter from "./routes/season.js";
app.use(seasonRouter);

import tradeRouter from "./routes/trade.js";
app.use(tradeRouter);

export default app;
