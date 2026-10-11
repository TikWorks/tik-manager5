using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json.Nodes;
using Tik.Hub.Rpc;

namespace Tik.Hub.Tests;

/// <summary>The JSON-RPC client against a fake sidecar (an HttpListener on 127.0.0.1).</summary>
public sealed class SidecarClientTests : IDisposable
{
    private readonly HttpListener _listener = new();
    private readonly CancellationTokenSource _stop = new();
    private readonly List<(SeenRequest Request, string Body)> _seen = [];

    /// <summary>What a test checks about a request, copied before the response closes it
    /// (Windows disposes the HttpListenerRequest with the response).</summary>
    private sealed record SeenRequest(
        string HttpMethod, Uri? Url, System.Collections.Specialized.NameValueCollection Headers,
        string? ContentType, long ContentLength64);

    public SidecarClientTests()
    {
        Port = FreePort();
        _listener.Prefixes.Add($"http://127.0.0.1:{Port}/");
        _listener.Start();
        _ = Task.Run(ServeAsync);
    }

    private int Port { get; }

    /// <summary>What the fake answers: (status, body) for a request body.</summary>
    private Func<JsonObject, (int Status, string Body)> Respond { get; set; } =
        req => (200, new JsonObject { ["jsonrpc"] = "2.0", ["id"] = req["id"]!.GetValue<long>(), ["result"] = null }.ToJsonString());

    private static int FreePort()
    {
        var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        var port = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        return port;
    }

    private async Task ServeAsync()
    {
        while (!_stop.IsCancellationRequested)
        {
            HttpListenerContext ctx;
            try
            {
                ctx = await _listener.GetContextAsync();
            }
            catch (Exception)
            {
                return;
            }
            using var reader = new StreamReader(ctx.Request.InputStream, Encoding.UTF8);
            var body = await reader.ReadToEndAsync();
            lock (_seen)
                _seen.Add((new SeenRequest(
                    ctx.Request.HttpMethod, ctx.Request.Url,
                    new System.Collections.Specialized.NameValueCollection(ctx.Request.Headers),
                    ctx.Request.ContentType, ctx.Request.ContentLength64), body));
            var (status, reply) = ctx.Request.Headers["Authorization"] == "Bearer secret"
                ? Respond((JsonObject)JsonNode.Parse(body)!)
                : (401, "{\"error\": \"missing or invalid bearer token\"}");
            var bytes = Encoding.UTF8.GetBytes(reply);
            ctx.Response.StatusCode = status;
            ctx.Response.ContentType = "application/json; charset=utf-8";
            ctx.Response.ContentLength64 = bytes.Length;
            await ctx.Response.OutputStream.WriteAsync(bytes);
            ctx.Response.Close();
        }
    }

    private SidecarClient Client(string token = "secret") => new(Port, token, TimeSpan.FromSeconds(10));

    [Fact]
    public async Task Sends_a_well_formed_request()
    {
        using var client = Client();
        await client.CallRawAsync("work_versions.details", new { handle = "p-1", workId = "w", includeDeleted = true });
        var (request, body) = _seen.Single();
        Assert.Equal("POST", request.HttpMethod);
        Assert.Equal("/rpc", request.Url!.AbsolutePath);
        Assert.Equal($"127.0.0.1:{Port}", request.Headers["Host"]);
        Assert.StartsWith("application/json", request.ContentType);
        Assert.Equal(Encoding.UTF8.GetByteCount(body), request.ContentLength64); // buffered, never chunked
        Assert.Null(request.Headers["Transfer-Encoding"]);
        Assert.Null(request.Headers["Origin"]);
        var json = JsonNode.Parse(body)!.AsObject();
        Assert.Equal("2.0", json["jsonrpc"]!.GetValue<string>());
        Assert.Equal("work_versions.details", json["method"]!.GetValue<string>());
        var p = json["params"]!.AsObject();
        Assert.Equal("p-1", p["handle"]!.GetValue<string>());
        Assert.Equal("w", p["work_id"]!.GetValue<string>()); // snake_case on the wire
        Assert.True(p["include_deleted"]!.GetValue<bool>());
    }

    [Fact]
    public async Task Ids_increase_and_no_params_sends_an_object()
    {
        using var client = Client();
        await client.CallRawAsync("engine.ping");
        await client.CallRawAsync("engine.ping");
        var ids = _seen.Select(s => JsonNode.Parse(s.Body)!["id"]!.GetValue<long>()).ToList();
        Assert.Equal([1, 2], ids);
        Assert.IsType<JsonObject>(JsonNode.Parse(_seen[0].Body)!["params"]);
    }

    [Fact]
    public async Task Deserializes_snake_case_results()
    {
        Respond = req => (200, $$$"""
            {"jsonrpc":"2.0","id":{{{req["id"]}}},"result":{"name":"tik-sidecar","protocol_version":2,
             "engine_version":"5.0.0.dev0","python_version":"3.12.1","platform":"linux","pid":7,"host":"ws1",
             "principal":{"id":"arda","name":"Arda","type":"user"},"capabilities":{"batch":true},"future_field":1}}
            """);
        using var client = Client();
        var hello = await client.CallAsync<Hello>("engine.hello");
        Assert.NotNull(hello);
        Assert.Equal(2, hello.ProtocolVersion);
        Assert.Equal("5.0.0.dev0", hello.EngineVersion);
        Assert.Equal("Arda", hello.Principal.Name);
    }

    [Fact]
    public async Task Rpc_errors_carry_code_and_type()
    {
        Respond = req => (200, $$$"""
            {"jsonrpc":"2.0","id":{{{req["id"]}}},"error":{"code":-32002,"message":"increment version required",
             "data":{"type":"IncrementVersionRequired","reason":"published"} } }
            """);
        using var client = Client();
        var ex = await Assert.ThrowsAsync<SidecarRpcException>(() => client.CallRawAsync("work_versions.save"));
        Assert.Equal(-32002, ex.Code);
        Assert.Equal("IncrementVersionRequired", ex.Type);
        Assert.Equal("increment version required", ex.RpcMessage);
        Assert.Equal("published", ex.RpcData!["reason"]!.GetValue<string>());
    }

    [Fact]
    public async Task Null_result_is_null()
    {
        using var client = Client();
        Assert.Null(await client.CallAsync<RecordDto>("work_versions.latest", new { handle = "p", workId = "w" }));
    }

    [Fact]
    public async Task Wrong_token_is_a_transport_error_with_status()
    {
        using var client = Client("wrong");
        var ex = await Assert.ThrowsAsync<SidecarTransportException>(() => client.CallRawAsync("engine.ping"));
        Assert.Equal(HttpStatusCode.Unauthorized, ex.Status);
        Assert.False(ex.Unreachable);
        Assert.Contains("bearer", ex.Message);
    }

    [Fact]
    public async Task Unreachable_sidecar_is_reported_as_such()
    {
        using var client = new SidecarClient(FreePort(), "secret", TimeSpan.FromSeconds(5));
        var ex = await Assert.ThrowsAsync<SidecarTransportException>(() => client.CallRawAsync("engine.ping"));
        Assert.True(ex.Unreachable);
    }

    public void Dispose()
    {
        _stop.Cancel();
        _listener.Close();
    }
}

public sealed class DiscoveryTests
{
    [Fact]
    public void Reads_a_discovery_file()
    {
        using var tmp = new TempDir();
        var path = tmp.Sub("sidecar.json");
        File.WriteAllText(path, """{"pid": 42, "port": 51234, "protocol_version": 2, "token": "abc", "version": "5.0.0"}""");
        var info = DiscoveryInfo.Read(path);
        Assert.Equal(new DiscoveryInfo(42, 51234, "abc", 2, "5.0.0"), info);
    }

    [Theory]
    [InlineData("")]
    [InlineData("not json")]
    [InlineData("""{"pid": 1}""")]
    [InlineData("""{"port": 1, "token": ""}""")]
    public void Malformed_files_are_ignored(string content)
    {
        using var tmp = new TempDir();
        var path = tmp.Sub("sidecar.json");
        File.WriteAllText(path, content);
        Assert.Null(DiscoveryInfo.Read(path));
        Assert.Null(DiscoveryInfo.Read(tmp.Sub("missing.json")));
    }

    [Fact]
    public async Task Stale_discovery_file_does_not_attach()
    {
        using var tmp = new TempDir();
        var path = tmp.Sub("sidecar.json");
        File.WriteAllText(path, """{"pid": 999999, "port": 1, "protocol_version": 2, "token": "abc"}""");
        Assert.Null(await SidecarConnection.TryAttachAsync(path));
    }

    [Fact]
    public void Launch_arguments_follow_the_protocol()
    {
        var args = SidecarConnection.LaunchArguments(new SidecarOptions { RuntimeDir = "/tmp/x", IdleTimeoutSeconds = 300 });
        Assert.Equal(["-m", "tik_manager5.sidecar", "--parent-stdin", "--idle-timeout", "300", "--runtime-dir", "/tmp/x"], args);
    }

    [Fact]
    public void Default_runtime_dir_matches_the_engine()
    {
        var dir = DiscoveryInfo.DefaultRuntimeDir();
        if (OperatingSystem.IsWindows())
            Assert.EndsWith(Path.Combine("Tik", "run"), dir);
        else
            Assert.True(dir.EndsWith(Path.Combine(".tik", "run")) || dir.EndsWith("/tik"), dir);
    }

    [Fact]
    public async Task Missing_python_says_so()
    {
        var options = new SidecarOptions { Python = "/nonexistent/python-for-tik", AllowAttach = false };
        var ex = await Assert.ThrowsAsync<SidecarException>(() => SidecarConnection.ConnectAsync(options));
        Assert.Contains("python", ex.Message, StringComparison.OrdinalIgnoreCase);
    }
}
