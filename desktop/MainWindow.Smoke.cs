using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace Meisai;

public partial class MainWindow
{
    private async void Smoke(object sender, RoutedEventArgs args)
    {
        var report = Environment.GetEnvironmentVariable("MEISAI_SMOKE_RESULT");
        if (report is null) return;
        try
        {
            async Task AdvanceAndCheckColors()
            {
                await Advance();
                CheckAccentText();
            }

            var captures = Environment.GetEnvironmentVariable("MEISAI_SMOKE_CAPTURE");
            var configPath = Path.Combine(Path.GetDirectoryName(report)!, ConnectionProfile.FileName);
            LoadDefaultProfile(Path.GetDirectoryName(report)!);
            var v7 = new DatabaseSettings("v7.example.invalid", "5433", "updsv7", "test", null, "verify-full");
            var phr = new DatabaseSettings("phr.example.invalid", "5434", "ohr", "test", null, "require");
            new ConnectionProfile(1, v7, phr).Save(configPath);
            LoadDefaultProfile(Path.GetDirectoryName(report)!);
            if (source.Snapshot(false) != v7 || target.Snapshot(false) != phr || validatedTarget ||
                File.ReadAllText(configPath).Contains("\"password\""))
                throw new InvalidOperationException("External settings were not prefilled correctly");
            new ConnectionProfile(1, v7 with { Password = "synthetic" }, phr).Save(configPath);
            LoadDefaultProfile(Path.GetDirectoryName(report)!);
            if (source.Snapshot(true).Password != "synthetic")
                throw new InvalidOperationException("Optional password did not round trip");
            File.WriteAllText(configPath, "{}");
            LoadDefaultProfile(Path.GetDirectoryName(report)!);
            if (source.Snapshot(false) != v7 || !Status.Text.Contains("読み込めません"))
                throw new InvalidOperationException("Invalid configuration was not handled");
            File.Delete(configPath);
            ShowStep(0);
            CheckAccentText();
            if (captures is not null) Capture(Path.Combine(captures, "native-start.png"));
            await AdvanceAndCheckColors();
            if (captures is not null) Capture(Path.Combine(captures, "native-connection.png"));
            source.SelectSample();
            await AdvanceAndCheckColors();
            target.SelectSample();
            await AdvanceAndCheckColors();
            await AdvanceAndCheckColors();
            if (monthChecks.Count != 3) throw new InvalidOperationException("Three months expected");
            monthChecks[0].IsChecked = monthChecks[2].IsChecked = true;
            await AdvanceAndCheckColors();
            await AdvanceAndCheckColors();
            if (result.GetProperty("inserted").GetInt32() != 8) throw new InvalidOperationException("Eight records expected");
            await AdvanceAndCheckColors();
            if (!verified || !result.GetProperty("matched").GetBoolean()) throw new InvalidOperationException("Readback mismatch");
            if (captures is not null)
            {
                Capture(Path.Combine(captures, "native-verified.png"));
                Width = 800;
                Height = 600;
                UpdateLayout();
                CheckAccentText();
                Capture(Path.Combine(captures, "native-compact.png"));
            }
            File.WriteAllText(report, "ok");
        }
        catch (Exception error) { File.WriteAllText(report, error.ToString()); }
        finally { Close(); }
    }

    private void CheckAccentText()
    {
        var badge = (Border)((StackPanel)((Border)Navigation.Children[step]).Child).Children[0];
        if (((TextBlock)badge.Child).Foreground is not SolidColorBrush number || number.Color != Colors.White ||
            NextButton.Foreground is not SolidColorBrush button || button.Color != Colors.White)
            throw new InvalidOperationException($"Step {step + 1} must use white text on solid orange.");
    }

    private void Capture(string path)
    {
        UpdateLayout();
        var content = (FrameworkElement)Content;
        var image = new RenderTargetBitmap((int)content.ActualWidth, (int)content.ActualHeight, 96, 96, PixelFormats.Pbgra32);
        image.Render(content);
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(image));
        using var file = File.Create(path);
        png.Save(file);
    }
}
