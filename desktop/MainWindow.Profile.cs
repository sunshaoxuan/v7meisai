using System.IO;
using System.Text.Json;
using System.Windows;
using Microsoft.Win32;

namespace Meisai;

public partial class MainWindow
{
    private const string ProfileFilter = "接続設定ファイル (*.json)|*.json";

    private void LoadDefaultProfile(string directory)
    {
        var path = Path.Combine(directory, ConnectionProfile.FileName);
        if (!File.Exists(path))
            return;
        try
        {
            ApplyProfile(path);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException)
        {
            Status.Foreground = Color("#A32619");
            Status.Text = "接続設定を読み込めません。meisai.config.json を確認してください。";
        }
    }

    private void ApplyProfile(string path)
    {
        var profile = ConnectionProfile.Read(path);
        source.Apply(profile.V7);
        target.Apply(profile.Phr);
        validatedTarget = false;
        Status.Text = "接続設定を読み込みました。";
    }

    private Task OpenProfile()
    {
        var dialog = new OpenFileDialog { Filter = ProfileFilter };
        Status.Text = "";
        if (dialog.ShowDialog(this) == true)
            ApplyProfile(dialog.FileName);
        return Task.CompletedTask;
    }

    private Task SaveProfile()
    {
        Status.Text = "";
        var choice = MessageBox.Show(this,
            "接続パスワードもファイルに保存しますか？「はい」を選ぶと平文で保存します。「いいえ」を選ぶと接続情報のみ保存します。",
            "接続設定を保存", MessageBoxButton.YesNoCancel, MessageBoxImage.Question, MessageBoxResult.No);
        if (choice == MessageBoxResult.Cancel)
            return Task.CompletedTask;

        var dialog = new SaveFileDialog
        {
            Filter = ProfileFilter, DefaultExt = ".json", FileName = ConnectionProfile.FileName,
            InitialDirectory = AppContext.BaseDirectory
        };
        if (dialog.ShowDialog(this) == true)
        {
            var includePassword = choice == MessageBoxResult.Yes;
            new ConnectionProfile(1, source.Snapshot(includePassword), target.Snapshot(includePassword)).Save(dialog.FileName);
            Status.Text = "接続設定を保存しました。";
        }
        return Task.CompletedTask;
    }
}
