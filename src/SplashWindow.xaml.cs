using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace LlmodelBox
{
    public partial class SplashWindow : Window
    {
        private static readonly Color AccentColor = Color.FromRgb(0x3b, 0x82, 0xf6);
        private static readonly Color ActiveRowTint = Color.FromArgb(0x16, 0x3b, 0x82, 0xf6);
        private static readonly Color ClearRowTint = Color.FromArgb(0x00, 0x3b, 0x82, 0xf6);
        private static readonly Color DoneColor = Color.FromRgb(0x22, 0xc5, 0x5e);
        private static readonly Color PendingDotColor = Color.FromRgb(0x28, 0x32, 0x47);
        private static readonly Color PendingTextColor = Color.FromRgb(0x64, 0x74, 0x8b);
        private static readonly Color ActiveTextColor = Color.FromRgb(0xf8, 0xfa, 0xfc);
        private static readonly Color DoneTextColor = Color.FromRgb(0xcb, 0xd5, 0xe1);

        private enum StepVisualState
        {
            Pending,
            Active,
            Done
        }

        private readonly Border[] _stepRows;
        private readonly Ellipse[] _stepDots;
        private readonly Ellipse[] _stepPulses;
        private readonly ScaleTransform[] _stepPulseScales;
        private readonly Path[] _stepChecks;
        private readonly TextBlock[] _stepTexts;
        private readonly StepVisualState[] _stepStates;

        private readonly SolidColorBrush[] _rowBrushes;
        private readonly SolidColorBrush[] _dotBrushes;
        private readonly SolidColorBrush[] _textBrushes;

        private readonly DispatcherTimer _percentTicker;
        private double _displayedPercent;
        private double _targetPercent;
        private bool _closing;

        public SplashWindow()
        {
            InitializeComponent();

            _stepRows = new[] { StepRow0, StepRow1, StepRow2, StepRow3, StepRow4, StepRow5 };
            _stepDots = new[] { StepDot0, StepDot1, StepDot2, StepDot3, StepDot4, StepDot5 };
            _stepPulses = new[] { StepPulse0, StepPulse1, StepPulse2, StepPulse3, StepPulse4, StepPulse5 };
            _stepPulseScales = new[] { StepPulseScale0, StepPulseScale1, StepPulseScale2, StepPulseScale3, StepPulseScale4, StepPulseScale5 };
            _stepChecks = new[] { StepCheck0, StepCheck1, StepCheck2, StepCheck3, StepCheck4, StepCheck5 };
            _stepTexts = new[] { StepText0, StepText1, StepText2, StepText3, StepText4, StepText5 };
            _stepStates = new StepVisualState[_stepRows.Length];

            _rowBrushes = new SolidColorBrush[_stepRows.Length];
            _dotBrushes = new SolidColorBrush[_stepRows.Length];
            _textBrushes = new SolidColorBrush[_stepRows.Length];

            for (int i = 0; i < _stepRows.Length; i++)
            {
                _rowBrushes[i] = new SolidColorBrush(ClearRowTint);
                _dotBrushes[i] = new SolidColorBrush(PendingDotColor);
                _textBrushes[i] = new SolidColorBrush(PendingTextColor);
                _stepRows[i].Background = _rowBrushes[i];
                _stepDots[i].Fill = _dotBrushes[i];
                _stepTexts[i].Foreground = _textBrushes[i];
            }

            _percentTicker = new DispatcherTimer(DispatcherPriority.Render)
            {
                Interval = TimeSpan.FromMilliseconds(16)
            };
            _percentTicker.Tick += OnPercentTick;

            Loaded += (_, __) =>
            {
                if (Resources["IntroStoryboard"] is Storyboard sb) sb.Begin();
            };

            Closed += (_, __) =>
            {
                _percentTicker.Stop();
            };
        }

        private void OnPercentTick(object? sender, EventArgs e)
        {
            double diff = _targetPercent - _displayedPercent;
            if (Math.Abs(diff) < 0.35)
            {
                _displayedPercent = _targetPercent;
                PercentText.Text = $"{(int)Math.Round(_displayedPercent)}%";
                _percentTicker.Stop();
                return;
            }

            _displayedPercent += diff * 0.28;
            PercentText.Text = $"{(int)Math.Round(_displayedPercent)}%";
        }

        // Updates the progress bar, smooth percentage readout, status line and step-row animations. Safe from any thread.
        public void SetProgress(double percent, string stage)
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.Invoke(() => SetProgress(percent, stage));
                return;
            }
            if (_closing) return;

            percent = Math.Max(0.0, Math.Min(100.0, percent));
            _targetPercent = percent;
            if (!_percentTicker.IsEnabled)
                _percentTicker.Start();

            double targetScale = percent / 100.0;
            var duration = percent >= 100.0 ? TimeSpan.FromMilliseconds(180) : TimeSpan.FromMilliseconds(260);
            var scaleAnim = new DoubleAnimation(targetScale, duration)
            {
                EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
            };
            ProgressScale.BeginAnimation(ScaleTransform.ScaleXProperty, scaleAnim);

            if (!string.IsNullOrEmpty(stage))
                StatusText.Text = stage;

            int active = StepIndexForPercent(percent);
            for (int i = 0; i < _stepRows.Length; i++)
            {
                var nextState = (percent >= 100.0 || i < active)
                    ? StepVisualState.Done
                    : (i == active ? StepVisualState.Active : StepVisualState.Pending);

                ApplyStepState(i, nextState);
            }
        }

        // Marks a specific step row as completed. Safe from any thread.
        public void SetStepDone(int index)
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.Invoke(() => SetStepDone(index));
                return;
            }
            if (index < 0 || index >= _stepRows.Length) return;
            ApplyStepState(index, StepVisualState.Done);
        }

        private void ApplyStepState(int index, StepVisualState state)
        {
            if (_stepStates[index] == state) return;
            _stepStates[index] = state;

            var colorDur = TimeSpan.FromMilliseconds(220);
            var ease = new CubicEase { EasingMode = EasingMode.EaseOut };

            switch (state)
            {
                case StepVisualState.Pending:
                    _rowBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(ClearRowTint, colorDur));
                    _dotBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(PendingDotColor, colorDur));
                    _textBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(PendingTextColor, colorDur));
                    _stepDots[index].BeginAnimation(OpacityProperty, new DoubleAnimation(1.0, colorDur));
                    _stepChecks[index].BeginAnimation(OpacityProperty, new DoubleAnimation(0.0, colorDur));
                    StopPulse(index);
                    break;

                case StepVisualState.Active:
                    _rowBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(ActiveRowTint, colorDur) { EasingFunction = ease });
                    _dotBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(AccentColor, colorDur));
                    _textBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(ActiveTextColor, colorDur));
                    _stepDots[index].BeginAnimation(OpacityProperty, new DoubleAnimation(1.0, colorDur));
                    _stepChecks[index].BeginAnimation(OpacityProperty, new DoubleAnimation(0.0, colorDur));
                    StartPulse(index);
                    break;

                case StepVisualState.Done:
                    _rowBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(ClearRowTint, colorDur) { EasingFunction = ease });
                    _dotBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(DoneColor, colorDur));
                    _textBrushes[index].BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(DoneTextColor, colorDur));
                    _stepDots[index].BeginAnimation(OpacityProperty, new DoubleAnimation(0.0, TimeSpan.FromMilliseconds(160)));
                    _stepChecks[index].BeginAnimation(OpacityProperty, new DoubleAnimation(1.0, TimeSpan.FromMilliseconds(220)));
                    StopPulse(index);
                    break;
            }
        }

        private void StartPulse(int index)
        {
            var opAnim = new DoubleAnimation(0.65, 0.0, TimeSpan.FromMilliseconds(950))
            {
                RepeatBehavior = RepeatBehavior.Forever,
                EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
            };
            var sxAnim = new DoubleAnimation(0.7, 1.85, TimeSpan.FromMilliseconds(950))
            {
                RepeatBehavior = RepeatBehavior.Forever,
                EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
            };
            var syAnim = new DoubleAnimation(0.7, 1.85, TimeSpan.FromMilliseconds(950))
            {
                RepeatBehavior = RepeatBehavior.Forever,
                EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
            };

            _stepPulses[index].BeginAnimation(OpacityProperty, opAnim);
            _stepPulseScales[index].BeginAnimation(ScaleTransform.ScaleXProperty, sxAnim);
            _stepPulseScales[index].BeginAnimation(ScaleTransform.ScaleYProperty, syAnim);
        }

        private void StopPulse(int index)
        {
            _stepPulses[index].BeginAnimation(OpacityProperty, null);
            _stepPulses[index].Opacity = 0.0;
            _stepPulseScales[index].BeginAnimation(ScaleTransform.ScaleXProperty, null);
            _stepPulseScales[index].BeginAnimation(ScaleTransform.ScaleYProperty, null);
            _stepPulseScales[index].ScaleX = 1.0;
            _stepPulseScales[index].ScaleY = 1.0;
        }

        public static int StepIndexForPercent(double percent)
        {
            if (percent < 16.0) return 0;
            if (percent < 34.0) return 1;
            if (percent < 52.0) return 2;
            if (percent < 72.0) return 3;
            if (percent < 88.0) return 4;
            return 5;
        }

        // Lets the bar cleanly reach 100% and all checkmarks settle, then smoothly scales/fades out.
        public void FadeOutAndClose(Action onClosed)
        {
            if (_closing) return;
            SetProgress(100.0, "Ready");
            _closing = true;
            _displayedPercent = 100.0;
            _targetPercent = 100.0;
            _percentTicker.Stop();
            PercentText.Text = "100%";

            var settleHold = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(180) };
            settleHold.Tick += (_, __) =>
            {
                settleHold.Stop();

                var exitEase = new CubicEase { EasingMode = EasingMode.EaseInOut };
                var dur = TimeSpan.FromMilliseconds(260);

                var fade = new DoubleAnimation(1.0, 0.0, dur) { EasingFunction = exitEase };
                var scaleX = new DoubleAnimation(1.0, 0.97, dur) { EasingFunction = exitEase };
                var scaleY = new DoubleAnimation(1.0, 0.97, dur) { EasingFunction = exitEase };
                var slideY = new DoubleAnimation(0.0, -8.0, dur) { EasingFunction = exitEase };

                fade.Completed += (_, __) =>
                {
                    onClosed();
                    Close();
                };

                WindowScale.BeginAnimation(ScaleTransform.ScaleXProperty, scaleX);
                WindowScale.BeginAnimation(ScaleTransform.ScaleYProperty, scaleY);
                WindowTranslate.BeginAnimation(TranslateTransform.YProperty, slideY);
                WindowShell.BeginAnimation(OpacityProperty, fade);
            };
            settleHold.Start();
        }
    }
}
