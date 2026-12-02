---
title: Agents Terminal
emoji: 🖥️
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
---

# Agents Terminal

تاب terminal لإدارة عدة AI agents: بوص + سكرتير كتابة + سكرتير برمجة، مع failover تلقائي ورفع على GitHub.

## التشغيل
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # حط مفاتيحك
uvicorn server:app --reload
```
افتح http://127.0.0.1:8000

## الأوامر
- أي نص: مهمة جديدة للبوص
- `/files`: عرض الملفات اللي كتبها المبرمج (مجلد workspace)
- `/push`: commit + push على GitHub

## ملاحظات أمان
- المفاتيح في `.env` على السيرفر فقط (متترفعش).
- السيرفر ما بينفذش أوامر shell، بيكتب ملفات جوه `workspace/` بس.
- لو هتنشره على النت، حط `ACCESS_PASSWORD`.
