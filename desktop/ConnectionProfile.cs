using System.IO;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Meisai;

internal sealed record DatabaseSettings(string Host, string Port, string Dbname, string User, string? Password, string Sslmode)
{
    public void Validate()
    {
        if (Host is null || Dbname is null || User is null ||
            !int.TryParse(Port, out var port) || port is < 1 or > 65535 ||
            Sslmode is not ("require" or "verify-full" or "disable"))
            throw new InvalidOperationException("接続設定ファイルの項目を確認してください。");
    }
}

internal sealed record ConnectionProfile(int Version, DatabaseSettings V7, DatabaseSettings Phr)
{
    public const string FileName = "meisai.config.json";
    private static readonly JsonSerializerOptions Format = new(JsonSerializerDefaults.Web)
    {
        WriteIndented = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
    };

    public static ConnectionProfile Read(string path)
    {
        using var file = File.OpenRead(path);
        if (file.Length > 64 * 1024)
            throw new InvalidOperationException("接続設定ファイルが大きすぎます。");
        var profile = JsonSerializer.Deserialize<ConnectionProfile>(file, Format);
        if (profile is null || profile.Version != 1 || profile.V7 is null || profile.Phr is null)
            throw new InvalidOperationException("接続設定ファイルの形式を確認してください。");
        profile.V7.Validate();
        profile.Phr.Validate();
        return profile;
    }

    public void Save(string path)
    {
        V7.Validate();
        Phr.Validate();
        var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (var file = new FileStream(temporary, FileMode.CreateNew))
                JsonSerializer.Serialize(file, this, Format);
            File.Move(temporary, path, overwrite: true);
        }
        finally
        {
            File.Delete(temporary);
        }
    }
}
