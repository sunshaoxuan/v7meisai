using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Text.Json;

namespace Meisai;

sealed class Worker : IDisposable
{
    private Process? process;
    private string? workDir;

    private void Start()
    {
        var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("PayrollWorker.exe");
        var info = new ProcessStartInfo
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            StandardInputEncoding = new UTF8Encoding(false),
            StandardOutputEncoding = new UTF8Encoding(false)
        };
        if (resource is not null)
        {
            workDir = Directory.CreateTempSubdirectory("v7-phr-").FullName;
            info.FileName = Path.Combine(workDir, "PayrollWorker.exe");
            using (resource)
            using (var target = File.Create(info.FileName))
                resource.CopyTo(target);
        }
        else
        {
            info.FileName = Environment.GetEnvironmentVariable("MEISAI_DEV_PYTHON") ?? "python";
            info.ArgumentList.Add(Path.GetFullPath("app.py"));
        }
        var data = Environment.GetEnvironmentVariable("MEISAI_TEST_DATA");
        if (!string.IsNullOrWhiteSpace(data))
            info.ArgumentList.Add(data);
        process = Process.Start(info) ?? throw new IOException();
    }

    public async Task<JsonElement> Call(string action, object data)
    {
        if (process is null)
            await Task.Run(Start);
        var running = process!;
        await running.StandardInput.WriteLineAsync(JsonSerializer.Serialize(new { action, data }));
        await running.StandardInput.FlushAsync();
        var line = await running.StandardOutput.ReadLineAsync() ?? throw new IOException();
        using var response = JsonDocument.Parse(line);
        if (response.RootElement.TryGetProperty("error", out var error))
            throw new InvalidOperationException(error.GetString());
        return response.RootElement.Clone();
    }

    public void Dispose()
    {
        if (process is not null)
        {
            process.StandardInput.Close();
            if (!process.WaitForExit(3000))
            {
                process.Kill(entireProcessTree: true);
                process.WaitForExit(3000);
            }
            process.Dispose();
        }
        if (workDir is not null && Directory.Exists(workDir))
            Directory.Delete(workDir, recursive: true);
    }
}
