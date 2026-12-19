// DWSIM oracle regeneration driver (experimental).
//
// Builds a small flowsheet headless through DWSIM.Automation and writes the
// result as JSON. v1 proves that DWSIM runs headless in CI with a heater +
// flash drum on real database compounds; assay-grade pseudo-compound feeds
// arrive once the pseudo-compound automation path is verified interactively.
using System;
using System.IO;
using System.Linq;
using System.Text;

class OracleCase
{
    static int Main(string[] args)
    {
        var outDir = args.Length > 0 ? args[0] : "oracle/dwsim/out";
        Directory.CreateDirectory(outDir);

        var interf = new DWSIM.Automation.Automation3();
        var sim = interf.CreateFlowsheet();

        // Stand-in feed: a naphtha-range mixture of real compounds.
        sim.AddCompound("n-heptane");
        sim.AddCompound("n-octane");
        sim.AddCompound("n-nonane");

        var feed = (DWSIM.Interfaces.IMaterialStream)sim.AddObject("MaterialStream", 50, 50, "FEED");
        var heater = (DWSIM.Interfaces.IUnitOperation)sim.AddObject("Heater", 100, 50, "FURNACE");
        var flash = (DWSIM.Interfaces.IUnitOperation)sim.AddObject("FlashTank", 150, 50, "FLASH");
        var vapor = (DWSIM.Interfaces.IMaterialStream)sim.AddObject("MaterialStream", 200, 20, "VAPOR");
        var liquid = (DWSIM.Interfaces.IMaterialStream)sim.AddObject("MaterialStream", 200, 80, "LIQUID");

        interf.ConnectObjects(feed.GraphicObject, heater.GraphicObject, -1, -1);
        interf.ConnectObjects(heater.GraphicObject, flash.GraphicObject, -1, -1);
        interf.ConnectObjects(flash.GraphicObject, vapor.GraphicObject, -1, -1);
        interf.ConnectObjects(flash.GraphicObject, liquid.GraphicObject, -1, -1);

        sim.SetProperty("FEED", "PROP_MS_0", 320.0);          // T (K)
        sim.SetProperty("FEED", "PROP_MS_2", 400000.0);       // P (Pa)
        sim.SetProperty("FEED", "PROP_MS_1", 27.78);          // mass flow (kg/s)
        sim.SetProperty("FEED", "PROP_MS_3", new double[] { 0.4, 0.4, 0.2 });
        sim.SetProperty("FURNACE", "PROP_HU_2", 643.0);       // outlet T (K)
        sim.SetProperty("FURNACE", "PROP_HU_1", 20000.0);     // dP (Pa)

        sim.PropertyPackages.Clear();
        sim.AddPropertyPackage("Peng-Robinson (PR)");

        interf.SolveFlowsheet(sim);

        var heaterDuty = Convert.ToDouble(heater.GetPropertyValue("PROP_HU_0"));   // kW? (see notes)
        var vaporFlow = Convert.ToDouble(vapor.GetPropertyValue("PROP_MS_1"));
        var liquidFlow = Convert.ToDouble(liquid.GetPropertyValue("PROP_MS_1"));

        var json = new StringBuilder();
        json.Append("{\n");
        json.Append("  \"generator\": \"dwsim 9.0.5 headless smoke\",\n");
        json.Append($"  \"vapor_flow_kg_s\": {vaporFlow},\n");
        json.Append($"  \"liquid_flow_kg_s\": {liquidFlow},\n");
        json.Append($"  \"heater_duty_raw\": {heaterDuty},\n");
        json.Append("  \"note\": \"smoke run; assay-grade fixture regen is a follow-up\"\n");
        json.Append("}\n");
        File.WriteAllText(Path.Combine(outDir, "dwsim_smoke.json"), json.ToString());
        Console.WriteLine(json.ToString());
        return 0;
    }
}
