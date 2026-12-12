# Looks Edit

Order form plus edit system: type an edit style, upload a song, add on-screen text and notes.
The system pulls matching Pinterest GIFs live and renders a beat-synced 1080x1920 edit.

Run locally: `docker build -t looks . && docker run -p 8080:8080 looks`, then open http://localhost:8080

Deploy: on render.com choose New -> Blueprint (or Web Service, Docker) and pick this repo.
See SYSTEM_PROMPT.md for how the system works.
