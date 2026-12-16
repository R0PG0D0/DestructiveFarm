from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from server import fofa_inventory
from server.project_status import get_project_status


mcp = FastMCP('RoundBreaker')
mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    structured_output=True,
)(get_project_status)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, openWorldHint=True),
    structured_output=True,
)
def run_fofa_look(fofa_query: str, asset_count: int) -> dict[str, object]:
    """Run the passive FOFA inventory used by Hunting Look.

    This tool only queries FOFA and creates local inventory files.  It never
    connects to returned assets or executes exploit code.
    """
    try:
        report = fofa_inventory.run(fofa_query, asset_count)
    except fofa_inventory.LookError as exc:
        return {'ok': False, 'error': str(exc)}
    return {
        'ok': True,
        'id': report['id'],
        'fofa_query': report['fofa_query'],
        'requested_count': report['requested_count'],
        'api_returned_count': report['api_returned_count'],
        'duplicate_count': report['duplicate_count'],
        'valid_count': report['valid_count'],
        'api_error': report['api_error'],
        'files': report['files'],
        'preview': report['preview'],
    }

if __name__ == '__main__':
    mcp.run(transport='stdio')
