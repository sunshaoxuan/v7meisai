using System.IO;
using System.Reflection;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Shapes;
using System.Windows.Media;
using Microsoft.Win32;

namespace Meisai;

public partial class MainWindow : Window
{
    private readonly Worker worker = new();
    private readonly string[] steps = ["開始", "V7 接続", "PHR 接続", "出力条件", "パッケージ確認", "PHR 取込", "照合結果"];
    private readonly string[] headings = ["過去月の給与明細を同期", "V7 に接続", "PHR に接続", "出力する給与明細を指定", "取り込む給与年月を選択", "PHR に取り込む", "照合結果"];
    private readonly string[] descriptions = [
        "集計済みの給与明細を V7 から出力し、対象月を選んで PHR に取り込みます。",
        "V7 の PostgreSQL に読み取り専用で接続します。",
        "給与データベースに接続します。出力のみの場合は後から設定できます。",
        "会社・給与体系と、集計済みの給与年月を選択してください。",
        "内容を確認し、取り込む月を選択してください。",
        "対象月と公開日時を確認してください。仮取込で職員・金額を照合できます。",
        "職員、支給日、支給額、控除額、差引支給額の照合結果です。"
    ];
    private readonly ConnectionForm source = new("updsv7");
    private readonly ConnectionForm target = new("ohr");
    private readonly ComboBox scope = new() { DisplayMemberPath = nameof(Scope.Label) };
    private readonly ComboBox pattern = new() { DisplayMemberPath = nameof(Pattern.Label) };
    private readonly TextBox first = new();
    private readonly TextBox last = new();
    private readonly DatePicker openDate = new();
    private readonly TextBox openTime = new() { Text = "09:00" };
    private readonly CheckBox dry = new() { Content = "一時テーブルで仮取込", IsChecked = true };
    private readonly CheckBox[] kinds = [new() { Content = "給与", IsChecked = true }, new() { Content = "賞与" }, new() { Content = "給与改定" }];
    private readonly List<CheckBox> monthChecks = [];
    private JsonElement package, inspection, result;
    private object? receipt;
    private bool validatedTarget, busy, returnToReview, verified;
    private int step;

    public MainWindow()
    {
        InitializeComponent();
        VersionText.Text = Assembly.GetExecutingAssembly().GetCustomAttributes<AssemblyMetadataAttribute>()
            .FirstOrDefault(value => value.Key == "MeisaiVersion")?.Value ?? "";
        scope.SelectionChanged += (_, _) =>
        {
            if (scope.SelectedItem is Scope item) { first.Text = item.First; last.Text = item.Last; }
        };
        Closing += (_, args) => { args.Cancel = busy; };
        Closed += (_, _) => worker.Dispose();
        ShowStep(0);
        LoadDefaultProfile(AppContext.BaseDirectory);
        Loaded += Smoke;
        SizeChanged += (_, args) =>
        {
            if ((args.PreviousSize.Width < 900) != (args.NewSize.Width < 900))
                RenderNavigation();
        };
    }

    private static Brush Color(string value) => new SolidColorBrush((Color)ColorConverter.ConvertFromString(value));

    private void ShowStep(int index)
    {
        step = index;
        Page.Children.Clear();
        PageTitle.Visibility = step == 0 ? Visibility.Collapsed : Visibility.Visible;
        Heading.Text = headings[step];
        Description.Text = descriptions[step];
        Scroller.ScrollToTop();
        Status.Text = "";
        RenderNavigation();
        BackButton.Visibility = step == 0 ? Visibility.Collapsed : Visibility.Visible;
        SkipButton.Visibility = step == 2 ? Visibility.Visible : Visibility.Collapsed;
        NextButton.Content = new[] { "開始", "接続を確認", "接続を確認", "明細を出力", "取込内容へ", "取込を実行", "照合を実行" }[step];
        switch (step)
        {
            case 0:
                Page.Children.Add(Introduction());
                break;
            case 1:
            case 2:
                Page.Children.Add(step == 1 ? source.Panel : target.Panel);
                Page.Children.Add(Option("接続設定を保存", SaveProfile));
                break;
            case 3:
                Add("会社・給与体系", scope);
                AddPair("開始年月（YYYY-MM）", first, "終了年月（YYYY-MM）", last);
                var categories = new WrapPanel();
                foreach (var item in kinds) { (item.Parent as Panel)?.Children.Remove(item); item.Margin = new Thickness(0,0,20,0); categories.Children.Add(item); }
                Add("対象種別", categories);
                break;
            case 4:
                RenderMonths(inspection.GetProperty("months"), true);
                var files = new WrapPanel { Margin = new Thickness(0,16,0,0) };
                files.Children.Add(Option("パッケージを保存", SavePackage));
                files.Children.Add(Option("別のパッケージを開く", async () => { if (await OpenPackage()) ShowStep(4); }));
                Page.Children.Add(files);
                break;
            case 5:
                Page.Children.Add(Notice(target.Caption + "　／　" + string.Join("、", SelectedMonths())));
                if (IsActual)
                {
                    Add("給与明細パターン", pattern);
                    AddPair("公開日", openDate, "公開時刻（時:分）", openTime);
                    Add("取込方法", dry);
                }
                break;
            case 6:
                if (verified) RenderMonths(result.GetProperty("actual"), false);
                else Page.Children.Add(Notice(result.TryGetProperty("dryRun", out var preview) && preview.GetBoolean()
                    ? $"仮取込　{result.GetProperty("inserted").GetInt32():N0} 件"
                    : $"取込　{result.GetProperty("inserted").GetInt32():N0} 件"));
                break;
        }
    }

    private void RenderNavigation()
    {
        Navigation.Children.Clear();
        for (int i = 0; i < steps.Length; i++)
        {
            var active = i == step;
            var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center };
            row.Children.Add(new Border {
                Width = 26, Height = 26, CornerRadius = new CornerRadius(13),
                Background = active ? (Brush)FindResource("Accent") : Color("#F8E9DF"),
                Child = new TextBlock { Text = (i + 1).ToString(), Foreground = (Brush)FindResource(active ? "OnAccent" : "Muted"),
                    FontWeight = FontWeights.Bold, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center }
            });
            row.Children.Add(new TextBlock { Text = ActualWidth < 900 && i == 4 ? "明細確認" : steps[i], Margin = new Thickness(6,0,0,0), FontSize = 13,
                VerticalAlignment = VerticalAlignment.Center, FontWeight = active ? FontWeights.Bold : FontWeights.Normal });
            Navigation.Children.Add(new Border { Child = row, Padding = new Thickness(3,7,3,7), Margin = new Thickness(3,6,3,7),
                CornerRadius = new CornerRadius(20), BorderThickness = new Thickness(1),
                BorderBrush = Color(active ? "#F5BE9F" : "#F2E4DB"), Background = Color(active ? "#FFF1E6" : "#FFFFFF") });
        }
    }

    private bool IsActual => package.GetProperty("format").GetInt32() == 2;

    private FrameworkElement Introduction()
    {
        var hero = new Grid { ClipToBounds = true, MinHeight = 340 };
        hero.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(3, GridUnitType.Star) });
        hero.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(2, GridUnitType.Star) });
        var text = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0,10,22,10) };
        text.Children.Add(new TextBlock { Text = "過去月の給与明細を", FontSize = 40, FontWeight = FontWeights.Bold, TextWrapping = TextWrapping.Wrap });
        text.Children.Add(new TextBlock { Text = "V7 から PHR へ", FontSize = 40, Foreground = Color("#F5531F"), FontWeight = FontWeights.Bold });
        text.Children.Add(new TextBlock { Text = descriptions[0], FontSize = 15, Foreground = Color("#635A55"),
            TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0,17,0,22), LineHeight = 25 });
        var actions = new WrapPanel();
        actions.Children.Add(Option("保存済みパッケージを開く", async () => { if (await OpenPackage()) ShowStep(4); }));
        actions.Children.Add(Option("接続設定を開く", OpenProfile));
        text.Children.Add(actions);
        hero.Children.Add(text);

        var art = new Grid { ClipToBounds = true };
        Grid.SetColumn(art, 1);
        art.Children.Add(new Ellipse { Width = 386, Height = 348, VerticalAlignment = VerticalAlignment.Top,
            Margin = new Thickness(-14,-60,-48,0), Fill = Color("#FFF0E6") });
        art.Children.Add(new Ellipse { Width = 226, Height = 226, Stroke = Color("#FFF0E8"), StrokeThickness = 25,
            HorizontalAlignment = HorizontalAlignment.Left, VerticalAlignment = VerticalAlignment.Bottom,
            Margin = new Thickness(-10,0,0,-130) });
        var panel = new StackPanel { Width = 188, HorizontalAlignment = HorizontalAlignment.Center,
            VerticalAlignment = VerticalAlignment.Center };
        panel.Children.Add(TransferCard("V7", "集計済み給与明細", "#E45420", "#FFF2E8"));
        panel.Children.Add(new TextBlock { Text = "↓", FontSize = 29, FontWeight = FontWeights.Bold,
            Foreground = Color("#087F87"), HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0,2,0,3) });
        panel.Children.Add(TransferCard("PHR", "取込・照合", "#097C84", "#E5F8F8"));
        art.Children.Add(panel);
        hero.Children.Add(art);
        return hero;
    }

    private static Border TransferCard(string title, string detail, string tint, string background)
    {
        var labels = new StackPanel();
        labels.Children.Add(new TextBlock { Text = title, FontSize = 24, Foreground = Color(tint), FontWeight = FontWeights.Bold });
        labels.Children.Add(new TextBlock { Text = detail, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0,5,0,0) });
        return new Border { Background = Color(background), BorderBrush = Color("#FFFFFF"),
            BorderThickness = new Thickness(2), CornerRadius = new CornerRadius(16),
            Padding = new Thickness(18,12,18,13), Child = labels };
    }

    private void Add(string label, FrameworkElement input)
    {
        Page.Children.Add(Field(label, input));
    }

    private static StackPanel Field(string label, FrameworkElement input)
    {
        System.Windows.Automation.AutomationProperties.SetName(input, label);
        var panel = new StackPanel { Margin = new Thickness(0,0,0,15) };
        panel.Children.Add(new TextBlock { Text = label, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0,0,0,6) });
        (input.Parent as Panel)?.Children.Remove(input);
        panel.Children.Add(input);
        return panel;
    }

    private void AddPair(string left, FrameworkElement a, string right, FrameworkElement b)
        => Page.Children.Add(Pair(Field(left,a),Field(right,b)));

    private static Grid Pair(FrameworkElement left, FrameworkElement right)
    {
        var row = new Grid();
        row.ColumnDefinitions.Add(new ColumnDefinition());
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16) });
        row.ColumnDefinitions.Add(new ColumnDefinition());
        row.Children.Add(left);
        Grid.SetColumn(right,2);
        row.Children.Add(right);
        return row;
    }

    private static Border Notice(string message) => new() {
        Background = Color("#FFF4EA"), CornerRadius = new CornerRadius(7),
        Margin = new Thickness(0,0,0,16), Padding = new Thickness(14),
        Child = new TextBlock { Text = message, TextWrapping = TextWrapping.Wrap, FontWeight = FontWeights.SemiBold }
    };

    private Button Option(string title, Func<Task> click)
    {
        var button = new Button { Content = title, Margin = new Thickness(0,0,8,5), HorizontalAlignment = HorizontalAlignment.Left };
        button.Click += async (_, _) => await Run(click);
        return button;
    }

    private string[] SelectedMonths() => monthChecks.Where(item => item.IsChecked == true).Select(item => (string)item.Content).ToArray();

    private void RenderMonths(JsonElement months, bool selectable)
    {
        var previouslySelected = SelectedMonths().ToHashSet();
        if (selectable) monthChecks.Clear();
        void Row(object month, string count, string amount, bool header = false)
        {
            var grid = new Grid();
            grid.ColumnDefinitions.Add(new ColumnDefinition());
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(105) });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(155) });
            var monthElement = month as FrameworkElement ?? new TextBlock { Text = (string)month, FontWeight = header ? FontWeights.SemiBold : FontWeights.Normal };
            grid.Children.Add(monthElement);
            foreach (var (value, col) in new[] { (count,1), (amount,2) })
            {
                var cell = new TextBlock { Text = value, TextAlignment = TextAlignment.Right, FontWeight = header ? FontWeights.SemiBold : FontWeights.Normal };
                Grid.SetColumn(cell,col);
                grid.Children.Add(cell);
            }
            Page.Children.Add(new Border { Child = grid, Padding = new Thickness(14,10,14,10),
                BorderBrush = Color("#F0E4DC"), BorderThickness = new Thickness(0,0,0,1),
                Background = Color(header ? "#FFF4EB" : "#FFFFFF") });
        }
        Row("給与年月", "明細件数", "差引支給額", true);
        foreach (var row in months.EnumerateArray())
        {
            var month = row.GetProperty("month").GetString()!;
            object cell = month;
            if (selectable)
            {
                var check = new CheckBox { Content = month, IsChecked = previouslySelected.Contains(month) };
                monthChecks.Add(check);
                cell = check;
            }
            Row(cell, row.GetProperty("count").GetInt64().ToString("N0"), row.GetProperty("total").GetInt64().ToString("N0") + " 円");
        }
    }

    private async Task Run(Func<Task> operation)
    {
        if (busy) return;
        busy = true;
        Page.IsEnabled = BackButton.IsEnabled = NextButton.IsEnabled = SkipButton.IsEnabled = false;
        Status.Foreground = Color("#635A55");
        Status.Text = "処理中です…";
        try { await operation(); }
        catch (InvalidOperationException error) { Status.Foreground = Color("#A32619"); Status.Text = error.Message; }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or System.ComponentModel.Win32Exception)
        {
            Status.Foreground = Color("#A32619");
            Status.Text = "ファイルまたは処理プログラムを開けません。";
        }
        finally { busy = false; Page.IsEnabled = BackButton.IsEnabled = NextButton.IsEnabled = SkipButton.IsEnabled = true; }
    }

    private void Back(object sender, RoutedEventArgs args)
    {
        if (!busy) ShowStep(returnToReview && step == 2 ? 4 : step == 4 ? (scope.Items.Count > 0 ? 3 : 0) : step - 1);
        returnToReview = false;
    }

    private async void Skip(object sender, RoutedEventArgs args) => await Run(async () =>
    {
        await worker.Call("/config/target", new { });
        validatedTarget = false;
        ShowStep(returnToReview ? 4 : 3);
        returnToReview = false;
    });

    private async void Next(object sender, RoutedEventArgs args) => await Run(Advance);

    private async Task Advance()
    {
        switch (step)
        {
            case 0: ShowStep(1); break;
            case 1:
                var connection = await worker.Call("/config/source", new { source = source.Mode, connection = source.Settings });
                if (!connection.GetProperty("ready").GetBoolean()) throw new InvalidOperationException("V7 の出力元を確認してください。");
                scope.ItemsSource = connection.TryGetProperty("options", out var options)
                    ? options.EnumerateArray().Select(item => new Scope(item.GetProperty("company").GetString()!, item.GetProperty("system").GetString()!,
                       item.GetProperty("first").GetString()!, item.GetProperty("last").GetString()!)).ToArray()
                    : new[] { new Scope("サンプル", "", "2026-01", "2026-03") };
                scope.SelectedIndex = 0;
                ShowStep(2);
                break;
            case 2:
                validatedTarget = false;
                var confirmed = await worker.Call("/config/target", new { target = target.Mode, connection = target.Settings });
                validatedTarget = confirmed.GetProperty("ready").GetBoolean();
                if (!validatedTarget) throw new InvalidOperationException("PHR の取込先を確認してください。");
                pattern.ItemsSource = confirmed.TryGetProperty("patterns", out var patterns)
                    ? patterns.EnumerateArray().Select(item => new Pattern(item.GetProperty("id").GetString()!, item.GetProperty("label").GetString()!)).ToArray() : null;
                pattern.SelectedIndex = 0;
                ShowStep(returnToReview ? 4 : 3);
                returnToReview = false;
                break;
            case 3:
                var selected = scope.SelectedItem as Scope ?? throw new InvalidOperationException("会社・給与体系を選択してください。");
                var categories = new[] { 0, 1, 3 }.Where((_, index) => kinds[index].IsChecked == true).ToArray();
                var exported = await worker.Call("/export", new { first = first.Text.Trim(), last = last.Text.Trim(),
                    company = selected.Company, system = selected.System, kinds = categories });
                await SetPackage(exported);
                ShowStep(4);
                break;
            case 4:
                if (SelectedMonths().Length == 0) throw new InvalidOperationException("取り込む給与年月を選択してください。");
                if (!validatedTarget || IsActual != (target.Mode == "phr-postgres"))
                {
                    returnToReview = true;
                    ShowStep(2);
                    Status.Text = "パッケージに対応する PHR の取込先を設定してください。";
                }
                else ShowStep(5);
                break;
            case 5:
                if (IsActual && dry.IsChecked != true && MessageBox.Show(this,
                    "選択した明細を PHR に本登録します。続行しますか？", Title, MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) != MessageBoxResult.Yes)
                { Status.Text = ""; return; }
                receipt = new { target = target.Mode, package, months = SelectedMonths(),
                    pattern = (pattern.SelectedItem as Pattern)?.Id, openDate = openDate.SelectedDate?.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture),
                    openTime = openTime.Text.Trim(), dryRun = dry.IsChecked == true };
                result = await worker.Call("/import", receipt);
                verified = false;
                ShowStep(6);
                break;
            case 6:
                if (verified) { busy = false; Close(); return; }
                var checkedResult = await worker.Call("/verify", receipt!);
                result = checkedResult;
                verified = true;
                ShowStep(6);
                NextButton.Content = "終了";
                bool matched = result.GetProperty("matched").GetBoolean();
                Status.Foreground = Color(matched ? "#08777C" : "#A32619");
                Status.Text = matched ? "選択した全明細が一致しました。" : "明細に差異があります。";
                break;
        }
    }


    private async Task SetPackage(JsonElement input)
    {
        inspection = await worker.Call("/inspect", new { package = input });
        package = input;
        monthChecks.Clear();
    }

    private async Task<bool> OpenPackage()
    {
        var dialog = new OpenFileDialog { Filter = "給与明細パッケージ (*.payroll.json)|*.payroll.json|JSON (*.json)|*.json" };
        if (dialog.ShowDialog(this) != true) { Status.Text = ""; return false; }
        var info = new FileInfo(dialog.FileName);
        if (info.Length > 8 * 1024 * 1024)
            throw new InvalidOperationException("パッケージのファイルサイズを確認してください。");
        using var doc = JsonDocument.Parse(await File.ReadAllBytesAsync(info.FullName));
        await SetPackage(doc.RootElement.Clone());
        return true;
    }

    private async Task SavePackage()
    {
        var dialog = new SaveFileDialog { Filter = "給与明細パッケージ (*.payroll.json)|*.payroll.json",
            FileName = "v7-" + package.GetProperty("months")[0].GetString() + ".payroll.json" };
        if (dialog.ShowDialog(this) != true) { Status.Text = ""; return; }
        await File.WriteAllTextAsync(dialog.FileName, package.GetRawText());
        Status.Text = "パッケージを保存しました。";
    }

    public sealed record Scope(string Company, string System, string First, string Last)
    {
        public string Label => System.Length == 0 ? Company : $"{Company} ／ {System}";
    }
    public sealed record Pattern(string Id, string Label);

    private sealed class ConnectionForm
    {
        private readonly ComboBox environment = new() { ItemsSource = new[] { "PostgreSQL", "サンプル" }, SelectedIndex = 0 };
        private readonly TextBox host = new();
        private readonly TextBox port = new() { Text = "5432" };
        private readonly TextBox database;
        private readonly TextBox user = new();
        private readonly PasswordBox password = new();
        private readonly ComboBox tls = new() { ItemsSource = new[] { "TLS 必須", "TLS 証明書を検証", "暗号化なし" }, SelectedIndex = 0 };
        private readonly string prefix;
        public StackPanel Panel { get; } = new();
        public void SelectSample() => environment.SelectedIndex = 1;
        public string Mode => prefix + (environment.SelectedIndex == 1 ? "-sample" : "-postgres");
        public string Caption => environment.SelectedIndex == 1 ? "PHR サンプル" : $"{host.Text}:{port.Text} ／ {database.Text}";
        private static readonly string[] TlsModes = ["require", "verify-full", "disable"];
        public object Settings => new { host = host.Text, port = port.Text, dbname = database.Text, user = user.Text,
            password = password.Password, sslmode = TlsModes[tls.SelectedIndex] };

        public DatabaseSettings Snapshot(bool includePassword) =>
            new(host.Text, port.Text, database.Text, user.Text, includePassword ? password.Password : null, TlsModes[tls.SelectedIndex]);

        public void Apply(DatabaseSettings settings)
        {
            environment.SelectedIndex = 0;
            host.Text = settings.Host;
            port.Text = settings.Port;
            database.Text = settings.Dbname;
            user.Text = settings.User;
            password.Password = settings.Password ?? "";
            tls.SelectedIndex = Array.IndexOf(TlsModes, settings.Sslmode);
        }

        public ConnectionForm(string name)
        {
            prefix = name == "ohr" ? "phr" : "v7";
            database = new TextBox { Text = name };
            Panel.Children.Add(Field("接続の種類", environment));
            var settings = new StackPanel();
            settings.Children.Add(Pair(Field("ホスト", host), Field("ポート", port)));
            settings.Children.Add(Pair(Field("データベース", database), Field("ユーザー", user)));
            settings.Children.Add(Pair(Field("パスワード", password), Field("接続の暗号化", tls)));
            Panel.Children.Add(settings);
            environment.SelectionChanged += (_, _) =>
                settings.Visibility = environment.SelectedIndex == 1 ? Visibility.Collapsed : Visibility.Visible;
        }
    }
}
