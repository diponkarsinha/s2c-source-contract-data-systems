"""Mock Ariba requests API on Azure Functions (Python v2 model, Flex Consumption).

GET /api/requests?page=n  ->  100 rows a page, an empty "result" after the last page.
Auth level FUNCTION: callers send the key in the x-functions-key header (ADF reads it from Key Vault).
"""

import json
import logging

import azure.functions as func
from requests_api import get_page, load_rows, parse_page

log = logging.getLogger(__name__)
app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)
ROWS = load_rows()  # read once per instance; the data ships inside the package


@app.route(route="requests", methods=["GET"])
def get_requests(req: func.HttpRequest) -> func.HttpResponse:
    try:
        page = parse_page(req.params.get("page"))
    except ValueError as err:
        return func.HttpResponse(
            json.dumps({"error": str(err)}),
            status_code=400,
            mimetype="application/json",
        )
    body = get_page(ROWS, page)
    log.info("requests page=%s rows=%s", page, len(body["result"]))
    return func.HttpResponse(
        json.dumps(body), status_code=200, mimetype="application/json"
    )
