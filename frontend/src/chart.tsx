import { useEffect, useRef } from "react";
import { init, use, graphic } from "echarts/core";
import { LineChart, BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
use([LineChart, BarChart, GridComponent, TooltipComponent, CanvasRenderer]);
export function Chart({
	values,
	second = [],
	hours = 24,
	stamp,
	finance = false,
	mini = false,
	color = "#32d3bd",
	label = "Operations",
}: {
	values: number[];
	second?: number[];
	hours?: number;
	stamp: string;
	finance?: boolean;
	mini?: boolean;
	color?: string;
	label?: string;
}) {
	const ref = useRef<HTMLDivElement>(null);
	useEffect(() => {
		if (!ref.current || !values.length) return;
		const chart = init(ref.current, undefined, mini ? {width:ref.current.clientWidth || 90,height:36} : {});
		const labels = values.map((_, i) =>
			finance
				? String(i + 1)
				: new Date(
						Date.parse(stamp) -
							((values.length - i) * hours * 3600000) / values.length,
					).toLocaleString("en-GB", {
						timeZone: "Asia/Jerusalem",
						...(hours > 24
							? { day: "numeric", month: "short" }
							: { hour: "2-digit", minute: "2-digit" }),
					}),
		);
		chart.setOption({
			animation: false,
			grid: {
				left: mini ? 0 : 6,
				right: mini ? 0 : 16,
				top: mini ? 2 : 18,
				bottom: mini ? 0 : 5,
				containLabel: !mini,
			},
			tooltip: {
				show: !mini,
				trigger: "axis",
				renderMode: "richText",
				confine: true,
				backgroundColor: "#202a34",
				borderColor: "#36404a",
				textStyle: { color: "#fff" },
			},
			xAxis: {
				type: "category",
				show: !mini,
				data: labels,
				boundaryGap: finance,
				axisLine: { show: false },
				axisTick: { show: false },
				axisLabel: { color: "#94a3b8", margin: 16, hideOverlap: true },
			},
			yAxis: {
				type: "value",
				show: !mini,
				splitNumber: 4,
				minInterval: finance ? 0 : 1,
				axisLabel: { color: "#94a3b8" },
				splitLine: { lineStyle: { color: "#27303b", type: "dashed" } },
			},
			series: [
				{
					type: finance ? "bar" : "line",
					name: label,
					data: values,
					showSymbol: false,
					smooth: 0.22,
					barMaxWidth: 19,
					lineStyle: { width: mini ? 1.6 : 2.5 },
					itemStyle: { color, borderRadius: 3 },
					areaStyle: {
						color: new graphic.LinearGradient(0, 0, 0, 1, [
							{ offset: 0, color: `${color}58` },
							{ offset: 1, color: `${color}00` },
						]),
					},
				},
				...(second.length
					? [
							{
								type: "line",
								name: "Failures",
								data: second,
								showSymbol: false,
								lineStyle: { color: "#f78b8b", width: 1.6 },
								itemStyle: { color: "#f78b8b" },
							},
						]
					: []),
			],
		});
		const observer = new ResizeObserver(() => chart.resize());
		observer.observe(ref.current);
		return () => {
			observer.disconnect();
			chart.dispose();
		};
	}, [values, second, stamp, hours, mini, color, finance, label]);
	return (
		<div
			ref={ref}
			className={mini ? "spark" : "plot"}
			role="img"
			aria-label={`${label} over time ${values.join(", ")}`}
		/>
	);
}
