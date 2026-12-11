# Business Dashboard

Streamlit app: stores income/expenses, shows growth ratios, AI insights via Groq.

## Run locally
    pip install -r requirements.txt
    cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # add your Groq key
    streamlit run app.py

## Deploy
Push to GitHub, then deploy on share.streamlit.io and paste GROQ_API_KEY in the app's Secrets.
Never commit secrets.toml or business.db.
