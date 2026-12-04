"""Flask entry point for GenAI Chat Studio."""

import os

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from pydantic import ValidationError
from werkzeug.exceptions import BadRequest, HTTPException

from services.gemini_service import MESSAGES, GenerationError, generate
from services.schemas import BODY_LIMIT, MODEL, ChatRequest


def create_app(config=None):
    if not os.environ.get("VERCEL"):
        load_dotenv()
    app = Flask(__name__, static_folder="public", static_url_path="")
    app.config.update(
        MAX_CONTENT_LENGTH=BODY_LIMIT,
        AI_ENABLED=os.environ.get("AI_ENABLED", "").lower() == "true",
        GEMINI_API_KEY=os.environ.get("GEMINI_API_KEY", "").strip(),
        GENERATE=generate,
    )
    app.config.update(config or {})

    def service_problem():
        if not app.config["AI_ENABLED"]:
            return "disabled"
        if not app.config["GEMINI_API_KEY"]:
            return "missing_key"
        return None

    def error_response(code, message, status, **details):
        return jsonify(error={"code": code, "message": message, **details}), status

    @app.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "font-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        if not request.path.startswith("/api/"):
            return error
        if error.code == 413:
            return error_response("body_limit", "This request exceeds 128 KiB.", 413)
        return error_response("http_error", error.name, error.code)

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        code = service_problem()
        return jsonify(
            status="ok", generation="disabled" if code else "available", model=MODEL,
            message=MESSAGES[code][0] if code else None,
        )

    @app.post("/api/chat", provide_automatic_options=False)
    def chat():
        origin = request.headers.get("Origin")
        # Vercel terminates TLS before the WSGI app. Use the known public scheme
        # in that environment and never trust a client-supplied forwarding header.
        scheme = "https" if os.environ.get("VERCEL") else request.scheme
        expected_origin = f"{scheme}://{request.host}"
        if (origin is not None and origin != expected_origin) or request.headers.get(
            "Sec-Fetch-Site"
        ) not in (None, "same-origin", "none"):
            return error_response("origin", "Chat requests must come from this site.", 403)
        if request.mimetype != "application/json":
            return error_response("content_type", "Send an application/json request.", 415)
        try:
            data = ChatRequest.model_validate(request.get_json())
        except BadRequest:
            return error_response("invalid_json", "Send valid JSON.", 400)
        except (ValidationError, RecursionError):
            return error_response(
                "invalid_request",
                "Check the prompt, instructions, history and model settings against the supported limits.",
                400,
            )

        problem = service_problem()
        if problem:
            return error_response(problem, *MESSAGES[problem])

        history, omitted = data.bounded_history()
        try:
            result = app.config["GENERATE"](app.config["GEMINI_API_KEY"], data, history)
        except GenerationError as error:
            details = {"model": MODEL, "attempted": True, "usage": error.usage}
            if error.retry_after is not None:
                details["retry_after"] = error.retry_after
            body, status = error_response(error.code, *MESSAGES[error.code], **details)
            if error.retry_after is not None:
                body.headers["Retry-After"] = str(error.retry_after)
            return body, status
        except Exception:
            app.logger.error("Unexpected Gemini generation failure.")
            return error_response(
                "generation_error", "Generation could not be completed. Try again shortly.", 500,
                model=MODEL, attempted=True, usage=None,
            )
        return jsonify(**result, history_omitted=omitted)

    return app


app = create_app()
