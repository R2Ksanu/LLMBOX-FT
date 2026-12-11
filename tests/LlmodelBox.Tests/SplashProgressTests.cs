using LlmodelBox;
using Xunit;

namespace LlmodelBox.Tests
{
    public class SplashProgressTests
    {
        [Theory]
        [InlineData(-5.0, 0)]
        [InlineData(0.0, 0)]
        [InlineData(8.0, 0)]
        [InlineData(24.0, 1)]
        [InlineData(42.0, 2)]
        [InlineData(62.0, 3)]
        [InlineData(80.0, 4)]
        [InlineData(94.0, 5)]
        [InlineData(100.0, 5)]
        public void StepIndexForPercent_MapsStartupStagesAccurately(double percent, int expectedIndex)
        {
            Assert.Equal(expectedIndex, SplashWindow.StepIndexForPercent(percent));
        }
    }
}
