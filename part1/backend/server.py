import json
import os
import re
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from flask import Flask, Response, request, send_from_directory
from waitress import create_server
from werkzeug.exceptions import BadRequest, NotFound, RequestEntityTooLarge

from .catalog.cache import CatalogCache
from .catalog.extract import extract_schema, sample_interfaces
from .catalog.relationships import profile_relationships, suggest_joins
from .catalog.table_cleanup import scan_table_cleanup
from .common import CapacityError, InputError, json_bytes
from .gateway import explain_schema, generate_sql, model_available, propose_table_cleanup
from .query.execute import run_select

APP_DIR = Path(__file__).resolve().parents[1]
DIST = APP_DIR / "dist"
MAX_BODY = 640 * 1024
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = MAX_BODY
catalog = CatalogCache(lambda connection: extract_schema(connection, include_interfaces=False))


def json_response(value, status=200):
    return Response(json_bytes(value), status, content_type="application/json; charset=utf-8")


def error_response(message, status):
    return json_response({"error": message}, status)


def schema(body):
    if body.get("includeInterfaces") is False:
        return catalog.capture(body.get("connection"), refresh=body.get("refresh") is True)
    return extract_schema(body.get("connection"))


HANDLERS = {
    "schema": schema,
    "interfaces": lambda body: sample_interfaces(
        body.get("connection"), **({"scope": body["scope"]} if "scope" in body else {})),
    "join-suggestions": lambda body: suggest_joins(body.get("connection"), body.get("source"), body.get("schema", "")),
    "relationship-profile": lambda body: profile_relationships(body.get("connection"), body.get("focus")),
    "table-cleanup": lambda body: scan_table_cleanup(body.get("connection"), body.get("schema", ""), body.get("offset", 0)),
    "cleanup-proposal": lambda body: propose_table_cleanup(body.get("kind"), body.get("candidate")),
    "generate": lambda body: generate_sql(body.get("question"), body.get("metadata")),
    "explain": lambda body: explain_schema(body.get("metadata")),
    "query": lambda body: run_select(body.get("connection"), body.get("sql")),
}


def error_message(error, route):
    if isinstance(error, InputError):
        return str(error)
    state = getattr(error, "sqlstate", None)
    if state in ("28P01", "28000"):
        return "PostgreSQL rejected the credentials."
    if state == "3D000":
        return "That database name was not found on the server."
    if state == "57014":
        return "The database operation timed out."
    if route == "query" and state and re.fullmatch(r"\d[A-Z\d]{4}", state):
        return error.diag.message_primary or str(error)
    if isinstance(error, psycopg.OperationalError):
        # libpq sometimes only supplies the server's text when startup fails.
        message = str(error)
        if "authentication failed" in message or "no password supplied" in message:
            return "PostgreSQL rejected the credentials."
        if re.search(r'database ".*" does not exist', message):
            return "That database name was not found on the server."
    if route == "generate":
        return "The model request failed. Check network access and try again."
    if route == "explain":
        return "The AI guide could not generate an explanation. Check the gateway configuration and try again."
    if route == "cleanup-proposal":
        return "The AI cleanup proposal failed. Check the gateway configuration and try again."
    return "The database request failed. Check the URL, network access, and TLS certificate."


@app.before_request
def enforce_local_host():
    port = request.environ["SERVER_PORT"]
    if request.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
        return error_response("Use the local explorer address.", 403)


@app.after_request
def protect_response(response):
    response.headers.update({
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'self'; form-action 'self'; frame-ancestors 'none'",
    })
    return response


@app.errorhandler(404)
@app.errorhandler(405)
def not_found(_error):
    return error_response("Page not found.", 404)


@app.get("/")
def index():
    return send_from_directory(DIST, "index.html")


@app.get("/assets/<path:name>")
def asset(name):
    return send_from_directory(DIST / "assets", name)


@app.get("/api/status")
def status():
    return json_response({"textToSql": model_available()})


@app.post("/api/<route>")
def api(route):
    handler = HANDLERS.get(route)
    if handler is None:
        raise NotFound()
    if request.headers.get("Origin") != f"http://{request.host}" or request.mimetype != "application/json":
        return error_response("Use a same-origin JSON request.", 403)
    try:
        body = json.loads(request.get_data(), parse_constant=_invalid_constant)
        if not isinstance(body, dict):
            raise ValueError
    except RequestEntityTooLarge:
        return error_response("Request is too large.", 400)
    except (BadRequest, ValueError, RecursionError):
        return error_response("Send a valid JSON object.", 400)
    try:
        return json_response(handler(body))
    except CapacityError as error:
        response = error_response(str(error), 503)
        response.headers["Retry-After"] = "2"
        return response
    except Exception as error:
        return error_response(error_message(error, route), 400)


def _invalid_constant(_value):
    raise ValueError


def main():
    for directory in (APP_DIR, APP_DIR.parent):
        load_dotenv(directory / ".env", interpolate=False)
    if not (DIST / "index.html").is_file():
        raise SystemExit("Build the React frontend with npm run build before starting the explorer.")
    server = create_server(app, host="127.0.0.1", port=int(os.environ.get("PORT") or 4173),
                           threads=48, max_request_body_size=1024 * 1024)
    print(f"Schema Explorer · http://127.0.0.1:{server.effective_port}", flush=True)
    server.run()


if __name__ == "__main__":
    main()
