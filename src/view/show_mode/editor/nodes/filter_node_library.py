"""Custom Node Library."""

from pyqtgraph.flowchart.NodeLibrary import NodeLibrary

from view.show_mode.editor.nodes.impl.adapters import (
    Adapter8bitToFloat,
    Adapter8BitToRangeFloat,
    Adapter16BitTo8BitNode,
    Adapter16BitToBoolNode,
    Adapter16bitToFloat,
    Adapter16BitToRangeFloat,
    AdapterColorToFloatsNode,
    AdapterColorToRGBNode,
    AdapterColorToRGBWANode,
    AdapterColorToRGBWNode,
    AdapterFloatTo8BitRange,
    AdapterFloatTo16BitRange,
    AdapterFloatToColorNode,
    AdapterFloatToRange,
    ColorBrightnessMixinNode,
    ColorToColorwheelAdapterNode,
    CombineTwo8BitToSingle16Bit,
    DimmerBrightnessMixinNode,
    Map8BitTo16Bit,
)
from view.show_mode.editor.nodes.impl.arithmetics import (
    ArithmeticExponentialNode,
    ArithmeticFloatTo8BitNode,
    ArithmeticFloatTo16BitNode,
    ArithmeticLogarithmNode,
    ArithmeticMACNode,
    ArithmeticMaximumNode,
    ArithmeticMinimumNode,
    ArithmeticRoundNode,
    Sum8BitNode,
    Sum16BitNode,
    SumFloatNode,
)
from view.show_mode.editor.nodes.impl.color_manip_nodes import ColorDirectorVFilterNode, ColorMixerVFilterNode
from view.show_mode.editor.nodes.impl.constants import (
    Constants8BitNode,
    Constants16BitNode,
    ConstantsColorNode,
    ConstantsFloatNode,
    PanTiltConstant,
)
from view.show_mode.editor.nodes.impl.debug import (
    Debug8BitNode,
    Debug16BitNode,
    DebugColorNode,
    DebugFloatNode,
    DebugRemote8BitNode,
    DebugRemote16BitNode,
    DebugRemoteColorNode,
    DebugRemoteFloatNode,
)
from view.show_mode.editor.nodes.impl.dimmer_director_node import DimmerDirectorNode
from view.show_mode.editor.nodes.impl.effects import (
    AutoTrackerNode,
    ChaserNode,
    CueListNode,
    EffectsStackNode,
    PropertyBasedCuesNode,
    SequencerNode,
    Shift8BitNode,
    Shift16BitNode,
    ShiftColorNode,
    ShiftFloatNode,
    StrobeGenerator8BitNode,
    StrobeGenerator16BitNode,
    StrobeGeneratorFloatNode,
)
from view.show_mode.editor.nodes.impl.faders import (
    FaderHSIANode,
    FaderHSIAUNode,
    FaderHSINode,
    FaderHSIUNode,
    FaderMainBrightness,
    FaderRawNode,
)
from view.show_mode.editor.nodes.impl.misc import EventSchedulerNode
from view.show_mode.editor.nodes.impl.routing import Switch8BitNode, Switch16BitNode, SwitchColorNode, SwitchFloatNode
from view.show_mode.editor.nodes.impl.scripting import LuaFilterNode
from view.show_mode.editor.nodes.impl.time import (
    EventCounterFilterNode,
    TimeNode,
    TimeSwitchOffDelay8BitNode,
    TimeSwitchOffDelay16BitNode,
    TimeSwitchOffDelayFloatNode,
    TimeSwitchOnDelay8BitNode,
    TimeSwitchOnDelay16BitNode,
    TimeSwitchOnDelayFloatNode,
)
from view.show_mode.editor.nodes.impl.trigonometics import (
    TrigonometricArcCosNode,
    TrigonometricArcSinNode,
    TrigonometricArcTanNode,
    TrigonometricCosineNode,
    TrigonometricSineNode,
    TrigonometricTangentNode,
)
from view.show_mode.editor.nodes.impl.universe_vfilter_node import UniverseVFilterNode
from view.show_mode.editor.nodes.impl.universenode import UniverseNode
from view.show_mode.editor.nodes.impl.waves import SawtoothWaveNode, SquareWaveNode, TriangleWaveNode
from view.show_mode.editor.nodes.import_node import ImportNode


class FilterNodeLibrary(NodeLibrary):
    """Custom Node Library."""

    def __init__(self) -> None:
        """Initialize the filter node library."""
        super().__init__()
        self._reload()

    def _reload(self) -> None:
        """Add filter node entries."""
        self._register_constants_nodes()
        self._register_debug_nodes()
        self._register_adapters_nodes()
        self._register_routing_nodes()
        self._register_arithmetic_nodes()
        self._register_trigonometric_nodes()
        self._register_wave_nodes()
        self._register_color_manip_nodes()
        self._register_time_nodes()
        self._register_fader_nodes()
        self._register_effect_nodes()
        self._register_scripting_nodes()
        self._register_misc_nodes()
        self.addNodeType(ImportNode, [("")])

    def _register_constants_nodes(self) -> None:
        """Register all the constants nodes."""
        # Add Node -> Constants sub menu
        self.addNodeType(Constants8BitNode, [("Constants",)])
        self.addNodeType(Constants16BitNode, [("Constants",)])
        self.addNodeType(ConstantsFloatNode, [("Constants",)])
        self.addNodeType(ConstantsColorNode, [("Constants",)])
        self.addNodeType(PanTiltConstant, [("Constants",)])

    def _register_debug_nodes(self) -> None:
        """Register all the debugs nodes."""
        # Add Node -> Debug sub menu
        self.addNodeType(Debug8BitNode, [("Debug", "Fish-Log")])
        self.addNodeType(Debug16BitNode, [("Debug", "Fish-Log")])
        self.addNodeType(DebugFloatNode, [("Debug", "Fish-Log")])
        self.addNodeType(DebugColorNode, [("Debug", "Fish-Log")])
        self.addNodeType(DebugRemote8BitNode, [("Debug",)])
        self.addNodeType(DebugRemote16BitNode, [("Debug",)])
        self.addNodeType(DebugRemoteFloatNode, [("Debug",)])
        self.addNodeType(DebugRemoteColorNode, [("Debug",)])

    def _register_adapters_nodes(self) -> None:
        """Register all the adapter nodes."""
        # Add Node -> Adapters sub menu
        self.addNodeType(Adapter16BitTo8BitNode, [("Adapters", "From 16 Bit")])
        self.addNodeType(Adapter16BitToBoolNode, [("Adapters", "From 16 Bit")])
        self.addNodeType(AdapterFloatToColorNode, [("Adapters", "From Float")])
        self.addNodeType(Adapter8bitToFloat, [("Adapters", "From 8 Bit")])
        self.addNodeType(Adapter16bitToFloat, [("Adapters", "From 16 Bit")])
        self.addNodeType(AdapterFloatTo8BitRange, [("Adapters", "From Float")])
        self.addNodeType(AdapterFloatTo16BitRange, [("Adapters", "From Float")])
        self.addNodeType(AdapterFloatToRange, [("Adapters", "From Float")])
        self.addNodeType(ArithmeticFloatTo8BitNode, [("Adapters", "From Float")])
        self.addNodeType(ArithmeticFloatTo16BitNode, [("Adapters", "From Float")])
        self.addNodeType(Adapter16BitToRangeFloat, [("Adapters", "From 16 Bit")])
        self.addNodeType(Adapter8BitToRangeFloat, [("Adapters", "From 8 Bit")])
        self.addNodeType(CombineTwo8BitToSingle16Bit, [("Adapters", "From 8 Bit")])
        self.addNodeType(Map8BitTo16Bit, [("Adapters", "From 8 Bit")])
        self.addNodeType(AdapterColorToRGBNode, [("Adapters", "From Color")])
        self.addNodeType(AdapterColorToRGBWNode, [("Adapters", "From Color")])
        self.addNodeType(AdapterColorToRGBWANode, [("Adapters", "From Color")])
        self.addNodeType(ColorToColorwheelAdapterNode, [("Adapters", "From Color")])
        self.addNodeType(AdapterColorToFloatsNode, [("Adapters", "From Color")])
        self.addNodeType(ColorBrightnessMixinNode, [("Adapters",)])
        self.addNodeType(DimmerBrightnessMixinNode, [("Adapters",)])
        self.addNodeType(UniverseNode, [("Adapters",)])
        self.addNodeType(UniverseVFilterNode, [("Adapters",)])

    def _register_arithmetic_nodes(self) -> None:
        """Register all the arithmetics nodes."""
        # Add Node -> Arithmetic sub menu
        self.addNodeType(ArithmeticMACNode, [("Arithmetics",)])
        self.addNodeType(ArithmeticRoundNode, [("Arithmetics",)])
        self.addNodeType(ArithmeticLogarithmNode, [("Arithmetics",)])
        self.addNodeType(ArithmeticExponentialNode, [("Arithmetics",)])
        self.addNodeType(ArithmeticMinimumNode, [("Arithmetics",)])
        self.addNodeType(ArithmeticMaximumNode, [("Arithmetics",)])
        self.addNodeType(Sum8BitNode, [("Arithmetics",)])
        self.addNodeType(Sum16BitNode, [("Arithmetics",)])
        self.addNodeType(SumFloatNode, [("Arithmetics",)])

    def _register_trigonometric_nodes(self) -> None:
        self.addNodeType(TrigonometricSineNode, [("Trigonometrics",)])
        self.addNodeType(TrigonometricCosineNode, [("Trigonometrics",)])
        self.addNodeType(TrigonometricTangentNode, [("Trigonometrics",)])
        self.addNodeType(TrigonometricArcSinNode, [("Trigonometrics",)])
        self.addNodeType(TrigonometricArcCosNode, [("Trigonometrics",)])
        self.addNodeType(TrigonometricArcTanNode, [("Trigonometrics",)])

    def _register_wave_nodes(self) -> None:
        """Register all the wave nodes."""
        self.addNodeType(SquareWaveNode, [("Waves",)])
        self.addNodeType(TriangleWaveNode, [("Waves",)])
        self.addNodeType(SawtoothWaveNode, [("Waves",)])

    def _register_time_nodes(self) -> None:
        """Register all the time nodes."""
        # Add Node -> Time sub menu
        self.addNodeType(TimeNode, [("Time",)])
        self.addNodeType(EventCounterFilterNode, [("Time",)])
        self.addNodeType(TimeSwitchOnDelay8BitNode, [("Time",)])
        self.addNodeType(TimeSwitchOnDelay16BitNode, [("Time",)])
        self.addNodeType(TimeSwitchOnDelayFloatNode, [("Time",)])
        self.addNodeType(TimeSwitchOffDelay8BitNode, [("Time",)])
        self.addNodeType(TimeSwitchOffDelay16BitNode, [("Time",)])
        self.addNodeType(TimeSwitchOffDelayFloatNode, [("Time",)])

    def _register_fader_nodes(self) -> None:
        """Register all the fader nodes."""
        # Add Node -> Filter Fader sub menu
        self.addNodeType(FaderMainBrightness, [("Filter Fader",)])
        self.addNodeType(FaderRawNode, [("Filter Fader",)])
        self.addNodeType(FaderHSINode, [("Filter Fader",)])
        self.addNodeType(FaderHSIANode, [("Filter Fader",)])
        self.addNodeType(FaderHSIUNode, [("Filter Fader",)])
        self.addNodeType(FaderHSIAUNode, [("Filter Fader",)])

    def _register_effect_nodes(self) -> None:
        self.addNodeType(ColorDirectorVFilterNode, [("Effects",)])
        self.addNodeType(ChaserNode, [("Effects",)])
        self.addNodeType(CueListNode, [("Effects",)])
        self.addNodeType(PropertyBasedCuesNode, [("Effects",)])
        self.addNodeType(AutoTrackerNode, [("Effects",)])
        self.addNodeType(EffectsStackNode, [("Effects",)])
        self.addNodeType(SequencerNode, [("Effects",)])
        self.addNodeType(StrobeGenerator8BitNode, [("Effects",)])
        self.addNodeType(StrobeGenerator16BitNode, [("Effects",)])
        self.addNodeType(StrobeGeneratorFloatNode, [("Effects",)])
        self.addNodeType(DimmerDirectorNode, [("Effects",)])

    def _register_routing_nodes(self) -> None:
        self.addNodeType(Shift8BitNode, [("Routing",)])
        self.addNodeType(Shift16BitNode, [("Routing",)])
        self.addNodeType(ShiftFloatNode, [("Routing",)])
        self.addNodeType(ShiftColorNode, [("Routing",)])
        self.addNodeType(Switch8BitNode, [("Routing",)])
        self.addNodeType(Switch16BitNode, [("Routing",)])
        self.addNodeType(SwitchFloatNode, [("Routing",)])
        self.addNodeType(SwitchColorNode, [("Routing",)])

    def _register_scripting_nodes(self) -> None:
        self.addNodeType(LuaFilterNode, [("Script",)])

    def _register_color_manip_nodes(self) -> None:
        self.addNodeType(ColorMixerVFilterNode, [("Color Manip",)])

    def _register_misc_nodes(self) -> None:
        self.addNodeType(EventSchedulerNode, [("Misc",)])
