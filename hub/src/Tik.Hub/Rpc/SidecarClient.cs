using System.Net;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Tik.Hub.Rpc;

/// <summary>Base of every sidecar failure.</summary>
public class SidecarException(string message) : Exception(message);

/// <summary>The HTTP layer refused the call (401, 403, ...) or the sidecar is unreachable (Status null).</summary>
public sealed class SidecarTransportException(HttpStatusCode? status, string message)
    : SidecarException(status is null ? message : $"{(int)status}: {message}")
{
    public HttpStatusCode? Status { get; } = status;
    public bool Unreachable => Status is null;
}

/// <summary>A JSON-RPC error object. <see cref="Type"/> is the stable data.type.</summary>
public sealed class SidecarRpcException(int code, string message, string type, JsonObject? data)
    : SidecarException($"{(type.Length > 0 ? type : code.ToString())}: {message}")
{
    public int Code { get; } = code;
    public string RpcMessage { get; } = message;
    public string Type { get; } = type;
    public JsonObject? RpcData { get; } = data;
}

/// <summary>
/// JSON-RPC 2.0 over <c>POST http://127.0.0.1:port/rpc</c> with the per-launch bearer token
/// (docs/sidecar-protocol.md, section 2). Bodies are buffered (no chunking), no proxy,
/// no Origin header.
/// </summary>
public sealed class SidecarClient : IDisposable
{
    public static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true,
    };

    private readonly HttpClient _http;
    private readonly string _token;
    private long _nextId;

    public SidecarClient(int port, string token, TimeSpan? timeout = null)
    {
        Port = port;
        _token = token;
        Uri = new Uri($"http://127.0.0.1:{port}/rpc");
        var handler = new SocketsHttpHandler
        {
            UseProxy = false,
            AutomaticDecompression = DecompressionMethods.None,
            PooledConnectionIdleTimeout = TimeSpan.FromSeconds(30),
        };
        _http = new HttpClient(handler) { Timeout = timeout ?? TimeSpan.FromSeconds(60) };
    }

    public int Port { get; }
    public Uri Uri { get; }

    /// <summary>Call one method and deserialize its result.</summary>
    public async Task<T?> CallAsync<T>(string method, object? parameters = null, CancellationToken ct = default)
    {
        var node = await CallRawAsync(method, parameters, ct).ConfigureAwait(false);
        return node is null ? default : node.Deserialize<T>(Json);
    }

    /// <summary>Call one method; returns the raw <c>result</c> (null for a JSON null).</summary>
    public async Task<JsonNode?> CallRawAsync(string method, object? parameters = null, CancellationToken ct = default)
    {
        var id = Interlocked.Increment(ref _nextId);
        var request = new JsonObject
        {
            ["jsonrpc"] = "2.0",
            ["id"] = id,
            ["method"] = method,
            ["params"] = parameters is null ? new JsonObject() : JsonSerializer.SerializeToNode(parameters, Json),
        };
        var response = await PostAsync(request.ToJsonString(), ct).ConfigureAwait(false) as JsonObject
            ?? throw new SidecarException($"unexpected response to {method}");
        if (response["error"] is JsonObject error)
        {
            var data = error["data"] as JsonObject;
            throw new SidecarRpcException(
                error["code"]?.GetValue<int>() ?? 0,
                error["message"]?.GetValue<string>() ?? "",
                data?["type"]?.GetValue<string>() ?? "",
                data);
        }
        return response["result"];
    }

    private async Task<JsonNode?> PostAsync(string body, CancellationToken ct)
    {
        var content = new ByteArrayContent(Encoding.UTF8.GetBytes(body));
        content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
        using var message = new HttpRequestMessage(HttpMethod.Post, Uri) { Content = content };
        message.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _token);
        HttpResponseMessage response;
        try
        {
            response = await _http.SendAsync(message, ct).ConfigureAwait(false);
        }
        catch (HttpRequestException ex)
        {
            throw new SidecarTransportException(null, $"sidecar unreachable: {ex.Message}");
        }
        catch (TaskCanceledException) when (!ct.IsCancellationRequested)
        {
            throw new SidecarTransportException(null, "sidecar did not answer in time");
        }
        using (response)
        {
            var text = await response.Content.ReadAsStringAsync(ct).ConfigureAwait(false);
            if (response.StatusCode == HttpStatusCode.NoContent)
                return null;
            if (!response.IsSuccessStatusCode)
            {
                var detail = text;
                try
                {
                    detail = JsonNode.Parse(text)?["error"]?.GetValue<string>() ?? text;
                }
                catch (JsonException)
                {
                }
                throw new SidecarTransportException(response.StatusCode, detail);
            }
            return JsonNode.Parse(text);
        }
    }

    public void Dispose() => _http.Dispose();
}
