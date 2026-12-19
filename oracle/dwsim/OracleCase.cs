// DWSIM oracle regeneration driver (experimental).
//
// v1 proves headless DWSIM operation in CI: a naphtha-range surrogate feed
// (real database compounds) through a heater + flash drum, results exported
// as JSON. The assay-grade fixture (pseudo-compound feed + distillation
// column via DWSIM's DistillationColumn API) is the next iteration; the
// connection pattern is documented in DWSIM.Automation.Tests.CSharp.
using System;
using System.IO;
using System.Linq;
using DWSIM.Interfaces.Enums.GraphicObjects;
using DWSIM.Thermodynamics.Streams;
using DWSIM.UnitOperations.Streams;
using DWSIM.UnitOperations.UnitOperations;

class OracleCase
{
    [STAThread]
    static int Main(string[] args)
    {
        var outDir = args.Length > 0 ? args[0] : "out";
        Directory.CreateDirectory(outDir);

        var interf = new DWSIM.Automation.Automation3();
        var sim = interf.CreateFlowsheet();

        sim.AddCompound("n-heptane");
        sim.AddCompound("n-octane");
        sim.AddCompound("n-nonane");

        var feed = (MaterialStream)sim.AddObject(ObjectType.MaterialStream, 50, 50, "FEED");
        var hot = (MaterialStream)sim.AddObject(ObjectType.MaterialStream, 150, 50, "HOT");
        var vapor = (MaterialStream)sim.AddObject(ObjectType.MaterialStream, 250, 20, "VAPOR");
        var liquid = (MaterialStream)sim.AddObject(ObjectType.MaterialStream, 250, 80, "LIQUID");
        var duty = (EnergyStream)sim.AddObject(ObjectType.EnergyStream, 100, 90, "DUTY");
        var heater = (Heater)sim.AddObject(ObjectType.Heater, 100, 50, "FURNACE");
        var flash = (FlashTank)sim.AddObject(ObjectType.FlashTank, 200, 50, "FLASH");

        heater.ConnectFeedMaterialStream(feed, 0);
        heater.ConnectProductMaterialStream(hot, 0);
        heater.ConnectEnergyStream(duty);
        flash.ConnectFeedMaterialStream(hot, 0);
        flash.ConnectProductMaterialStream(vapor, 0);
        flash.ConnectProductMaterialStream(liquid, 1);

        sim.CreateAndAddPropertyPackage("Peng-Robinson (PR)");

        // 27.78 kg/s of a 40/40/20 wt% naphtha surrogate, 320 K, 400 kPa.
        feed.SetTemperature(320.0);
        feed.SetPressure(400000.0);
        feed.SetMolarFlow(110.9 + 97.3 + 43.3);           // mol/s, consistent with below
        feed.SetOverallCompoundMolarFlow("n-heptane", 110.9);
        feed.SetOverallCompoundMolarFlow("n-octane", 97.3);
        feed.SetOverallCompoundMolarFlow("n-nonane", 43.3);

        heater.CalcMode = Heater.CalculationMode.OutletTemperature;
        heater.OutletTemperature = 643.0;
        heater.DeltaP = 20000.0;

        interf.CalculateFlowsheet2(sim);

        double dutyKw = duty.EnergyFlow.GetValueOrDefault();
        double heaterDuty = heater.Duty.GetValueOrDefault();
        double vaporKgS = vapor.GetMassFlow().GetValueOrDefault();
        double liquidKgS = liquid.GetMassFlow().GetValueOrDefault();
        double vaporT = vapor.GetTemperature().GetValueOrDefault();

        var json = string.Join("\n", new[]
        {
            "{",
            "  \"generator\": \"dwsim 9.0.5 headless smoke\",",
            $"  \"heater_duty_kw_energystream\": {dutyKw},",
            $"  \"heater_duty_kw_unit\": {heaterDuty},",
            $"  \"vapor_flow_kg_s\": {vaporKgS},",
            $"  \"liquid_flow_kg_s\": {liquidKgS},",
            $"  \"vapor_T_K\": {vaporT},",
            "  \"note\": \"smoke run; assay-grade fixture regen is a follow-up\"",
            "}"
        });
        File.WriteAllText(Path.Combine(outDir, "dwsim_smoke.json"), json + "\n");
        Console.WriteLine(json);
        return 0;
    }
}
