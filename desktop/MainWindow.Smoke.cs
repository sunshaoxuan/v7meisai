using System.IO;
using System.Windows;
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
            var captures = Environment.GetEnvironmentVariable("MEISAI_SMOKE_CAPTURE");
            if (captures is not null) Capture(Path.Combine(captures, "native-start.png"));
            await Advance();
            if (captures is not null) Capture(Path.Combine(captures, "native-connection.png"));
            source.SelectSample();
            await Advance();
            target.SelectSample();
            await Advance();
            await Advance();
            if (monthChecks.Count != 3) throw new InvalidOperationException("Three months expected");
            monthChecks[0].IsChecked = monthChecks[2].IsChecked = true;
            await Advance();
            await Advance();
            if (result.GetProperty("inserted").GetInt32() != 8) throw new InvalidOperationException("Eight records expected");
            await Advance();
            if (!verified || !result.GetProperty("matched").GetBoolean()) throw new InvalidOperationException("Readback mismatch");
            if (captures is not null)
            {
                Capture(Path.Combine(captures, "native-verified.png"));
                Width = 800;
                Height = 600;
                UpdateLayout();
                Capture(Path.Combine(captures, "native-compact.png"));
            }
            File.WriteAllText(report, "ok");
        }
        catch (Exception error) { File.WriteAllText(report, error.ToString()); }
        finally { Close(); }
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
