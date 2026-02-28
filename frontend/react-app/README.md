React (Vite) frontend for SQL-Chatbot-POC

This folder contains a minimal Vite + React app that posts natural-language questions to the backend `/query` endpoint and displays the response.

Quick start
1. Install dependencies

```bash
cd frontend/react-app
npm install
```

2. Start the dev server

```bash
npm run dev
# Vite will show a URL such as http://localhost:5173 — open it in your browser
```

3. Configure API endpoint
- By default the app POSTs to `http://localhost:8000/query`.
- To change the backend URL during development, create a `.env` file in this folder with:

```
VITE_API_URL=http://your-backend-host:8000
```

(Do not include the `/query` suffix — the app will append `/query` automatically.)

Notes
- The backend `main1.py` already enables CORS, so the dev server should be able to call it directly.
- For production you can `npm run build` and serve the `dist` folder with any static server.

Next steps (optional)
- Add form validation and improved error handling
- Add a "Show schema" button that requests a new endpoint returning schema/sample rows
- Add an explicit flow to perform web searches only after user confirmation (separate backend endpoint)
